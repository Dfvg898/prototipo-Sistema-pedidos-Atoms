from django.shortcuts import render, redirect, get_object_or_404
from django.contrib import messages
from django.utils import timezone
from django.db.models import Q, Sum
from django.views.decorators.http import require_POST
from .models import AsignacionDespacho, Cliente, DetallePedido, Pedido, Pago
from usuarios.decorators import rol_requerido, guardar_bitacora
from usuarios.models import AvisoWhatsApp, BitacoraEvento, Usuario, Repartidor
from usuarios.notificaciones import registrar_aviso_whatsapp
from usuarios.forms import costo_despacho_actual
from catalogo.models import Producto, OpcionPersonalizacion
from django.db import transaction
from django.utils.http import url_has_allowed_host_and_scheme
# Create your views here.

#horario de atencion (hora de Chile): martes a domingo de 19:00 a 02:00, lunes cerrado
HORA_APERTURA = 19
HORA_CIERRE = 2
MENSAJE_CERRADO = 'El local esta cerrado. Atendemos de martes a domingo, de 19:00 a 02:00.'

#True: se respeta el horario. False: el local siempre esta abierto (sirve para presentar o probar)
HORARIO_ACTIVO = True


#revisa si el local esta abierto
def local_abierto():
    if not HORARIO_ACTIVO:
        return True

    ahora = timezone.localtime()
    hora_actual = ahora.hour
    dia = ahora.weekday()  #0 = lunes, 1 = martes ... 6 = domingo

    #de 19:00 a 23:59 se atiende todos los dias menos el lunes
    if hora_actual >= HORA_APERTURA:
        return dia != 0

    #de 00:00 a 01:59 sigue el turno de la noche anterior,
    #asi que la madrugada del martes esta cerrada (es el turno del lunes)
    if hora_actual < HORA_CIERRE:
        return dia != 1

    return False


#Listar Pedidos
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
def ver_pedidos(request):
    #Consulta el pedido segun su estado
    pedidos_recibidos = Pedido.objects.filter(
        estado='RECI'
    ).order_by('fecha_creacion')

    pedidos_preparacion = Pedido.objects.filter(
        estado='PREP'
    ).order_by('fecha_creacion')

    pedidos_listos = Pedido.objects.filter(
        estado='LIST'
    ).order_by('fecha_creacion')

    pedidos_camino = Pedido.objects.filter(
        estado='ECAM'
    ).order_by('fecha_creacion')

    #Se envia el pedido a la plantilla html
    return render(request, "pedidos/pedido.html", {
        'pedidos_recibidos': pedidos_recibidos,
        'pedidos_preparacion': pedidos_preparacion,
        'pedidos_listos': pedidos_listos,
        'pedidos_camino': pedidos_camino,
    })

#estados a los que puede pasar cada estado
SIGUIENTES_ESTADOS = {
    'RECI': ['PREP', 'CANC'],
    'PREP': ['LIST', 'CANC'],
    'LIST': ['ECAM', 'ENTR', 'CANC'],
    'ECAM': ['ENTR', 'CANC'],
    'ENTR': [],
    'CANC': [],
}

#Cambiar estado del pedido
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO, Usuario.Rol.REPARTIDOR)
@require_POST
@transaction.atomic
def cambiar_estado(request, pedido_id):
    pedido = get_object_or_404(Pedido.objects.select_for_update(), pk=pedido_id)
    estado_anterior = pedido.estado
    nuevo_estado = request.POST.get('estado')
    pago = Pago.objects.filter(pedido=pedido).first()

    #el repartidor vuelve a su lista de entregas, el resto al tablero
    if request.user.rol == Usuario.Rol.REPARTIDOR:
        volver = 'lista_delivery'
    else:
        volver = 'ver_pedidos'

    #el repartidor solo puede cambiar sus pedidos a En camino o Entregado
    if request.user.rol == Usuario.Rol.REPARTIDOR:
        es_suyo = pedido.repartidor_id is not None and pedido.repartidor_id == request.user.repartidor_id
        if not es_suyo or nuevo_estado not in ['ECAM', 'ENTR']:
            messages.error(request, 'Solo puedes actualizar tus pedidos asignados')
            return redirect(volver)

    #se revisa que el cambio siga el camino permitido
    if nuevo_estado not in SIGUIENTES_ESTADOS.get(pedido.estado, []):
        messages.error(request, 'No se puede hacer ese cambio de estado')
        return redirect(volver)

    #En camino: solo despacho y con repartidor asignado
    if nuevo_estado == 'ECAM':
        if pedido.modalidad_entrega != 'DESP':
            messages.error(request, 'Solo los pedidos con despacho pueden estar En camino')
            return redirect(volver)
        if pedido.repartidor is None:
            messages.error(request, 'Primero asigna un repartidor')
            return redirect(volver)

    #Entregado: el pago debe estar confirmado
    if nuevo_estado == 'ENTR':
        if pedido.modalidad_entrega == 'DESP' and pedido.estado != 'ECAM':
            messages.error(request, 'El pedido debe estar En camino antes de entregarse')
            return redirect(volver)
        #si se cobro en efectivo o tarjeta al entregar, se confirma el pago
        if request.POST.get('cobrado') and pago and pago.medio_pago != 'TRAN' and pago.estado == 'PEND':
            confirmar_pago(request, pago)
        if pago is None or pago.estado != 'PAGA':
            messages.error(request, 'No se puede entregar: el pago no esta confirmado')
            return redirect(volver)

    #Cancelado: el motivo es obligatorio y se guarda en su propio campo
    if nuevo_estado == 'CANC':
        motivo = request.POST.get('motivo_cancelacion', '').strip()
        detalle = request.POST.get('detalle', '').strip()
        if motivo == '' or (motivo == 'Otro' and detalle == ''):
            messages.error(request, 'Debes escribir el motivo de la cancelacion')
            return redirect(volver)
        if detalle:
            motivo = motivo + ' - ' + detalle
        pedido.motivo_cancelacion = motivo

        #si el pedido ya estaba pagado se registra la devolucion
        if pago and pago.estado == 'PAGA':
            pago.estado = 'DEVU'
            pago.save()
            guardar_bitacora(request, BitacoraEvento.TipoEvento.DEVOLUCION_PAGO,
                             f'Devolucion del pago del pedido {pedido.folio}', pedido)
            messages.warning(request, 'El pedido estaba pagado: hay que devolver el dinero')

        #se devuelve el stock de los productos
        for detalle_pedido in pedido.detalle.all():
            producto = detalle_pedido.producto
            producto.stock = producto.stock + detalle_pedido.cantidad
            producto.save()

    pedido.estado = nuevo_estado
    pedido.save()

    #se registra el cambio en la bitacora
    descripcion = f'Pedido {pedido.folio}: {estado_anterior} a {nuevo_estado}'
    if nuevo_estado == 'CANC':
        descripcion = descripcion + f'. Motivo: {pedido.motivo_cancelacion}'
    guardar_bitacora(request, BitacoraEvento.TipoEvento.CAMBIO_ESTADO_PEDIDO, descripcion, pedido)

    if nuevo_estado == "LIST":
        registrar_aviso_whatsapp(pedido, AvisoWhatsApp.Evento.LISTO, estado_anterior=estado_anterior)
    messages.success(request, 'El estado del pedido fue actualizado correctamente')
    return redirect(volver)

#historial de pedido
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
def historial_pedidos(request):
    #se busca todos los pedidos
    pedidos = Pedido.objects.all().order_by('-fecha_creacion')
    #se obtiene los filtros del formulario
    fecha_inicio = request.GET.get('fecha_inicio', '')
    fecha_fin = request.GET.get('fecha_fin', '')
    busqueda = request.GET.get('busqueda', '')

    #filtrar por fecha de inicial-final-folio o nombre
    if fecha_inicio:
        pedidos = pedidos.filter(fecha_creacion__date__gte=fecha_inicio)
    if fecha_fin:
        pedidos = pedidos.filter(fecha_creacion__date__lte=fecha_fin)
    if busqueda:
        pedidos = pedidos.filter(Q(folio__icontains=busqueda) | Q(cliente__nombre__icontains=busqueda))

    #resumen de ventas: no se cuentan los pedidos cancelados
    pedidos_validos = pedidos.exclude(estado='CANC').filter(pago__estado='PAGA')
    total_ventas = pedidos_validos.aggregate(total=Sum('total'))['total'] or 0

    #productos mas vendidos (los 5 con mas unidades)
    mas_vendidos = list(
        DetallePedido.objects.filter(pedido__in=pedidos_validos)
        .values('nombre_producto')
        .annotate(unidades=Sum('cantidad'))
        .order_by('-unidades')[:5]
    )
    #el primero es el maximo: sirve para calcular el largo de las barras
    maximo_vendido = mas_vendidos[0]['unidades'] if mas_vendidos else 1

    #se refleja los resultados al html
    return render(request, 'pedidos/historial.html', {
        'pedidos': pedidos.select_related('cliente', 'pago').prefetch_related('detalle'),
        'fecha_inicio': fecha_inicio,
        'fecha_fin': fecha_fin,
        'busqueda': busqueda,
        'total_ventas': total_ventas,
        'cantidad_pedidos': pedidos_validos.count(),
        'mas_vendidos': mas_vendidos,
        'maximo_vendido': maximo_vendido,
    })


#medios de pago
@transaction.atomic
def seleccionar_pago(request, pedido_id):
    pedidos = Pedido.objects.all()
    personal = request.user.is_authenticated and request.user.rol in (Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
    if not personal:
        pedidos = pedidos.filter(pk__in=request.session.get('pedidos_checkout', []))
    if request.method == 'POST':
        pedidos = pedidos.select_for_update()
    pedido = get_object_or_404(pedidos, pk=pedido_id)
    pago = Pago.objects.filter(pedido=pedido).first()#buscar el pedido si ya tiene pago registrado

    if request.method == 'POST':
        if pago and pago.estado == 'PAGA':
            messages.error(request, 'El pedido ya tiene un pago confirmado.')
            return redirect('seleccionar_pago', pedido_id=pedido.pk)
        medio_pago = request.POST.get('medio_pago')
        #validamos el medio de pago
        medios_validos = [medio[0] for medio in Pago.MEDIOS_PAGO]
        #se queda en pendiente la trasferencia para su verificacion
        if medio_pago in medios_validos:
            if medio_pago == 'TRAN':
                estado_pago = 'VERI'
            else:
                estado_pago = 'PEND'

            pago, creado = Pago.objects.update_or_create(
                pedido=pedido,
                defaults={
                    'medio_pago':medio_pago,
                    'estado':estado_pago,
                    'monto':pedido.total,
                    'referencia_transferencia':request.POST.get(
                        'referencia_transferencia', '').strip()
                })
            if medio_pago == 'EFEC':
                registrar_aviso_whatsapp(pedido, AvisoWhatsApp.Evento.CONFIRMACION)
            #ya no se muestra un mensaje: la pagina muestra la confirmacion completa
            return redirect('seleccionar_pago',pedido_id=pedido.id)
        else:
            messages.error(request, 'Selecciona un medio de pago válido')

    #pasos para el seguimiento del pedido
    if pedido.modalidad_entrega == 'DESP':
        pasos = [('RECI', 'Recibido'), ('PREP', 'En preparación'), ('LIST', 'Listo'),
                 ('ECAM', 'En camino'), ('ENTR', 'Entregado')]
    else:
        pasos = [('RECI', 'Recibido'), ('PREP', 'En preparación'), ('LIST', 'Listo para retirar'),
                 ('ENTR', 'Entregado')]

    #se marca cada paso como hecho, actual o pendiente
    seguimiento = []
    ya_paso = True
    for codigo, nombre in pasos:
        if codigo == pedido.estado:
            seguimiento.append({'nombre': nombre, 'clase': 'actual'})
            ya_paso = False
        elif ya_paso:
            seguimiento.append({'nombre': nombre, 'clase': 'hecho'})
        else:
            seguimiento.append({'nombre': nombre, 'clase': ''})

    #el pedido esta confirmado cuando tiene un pago que no fue rechazado
    confirmado = pago is not None and pago.estado != 'RECH'

    return render(request, 'pedidos/pagos.html',{
        'pedido':pedido,
        'pago':pago,
        'medios_pago':Pago.MEDIOS_PAGO,
        'seguimiento':seguimiento,
        'confirmado':confirmado,
    })

#marca un pago como pagado y lo guarda en la bitacora
def confirmar_pago(request, pago):
    pago.estado = 'PAGA'
    pago.fecha_registro = timezone.now()
    pago.verificado_por = request.user
    pago.save()
    guardar_bitacora(request, BitacoraEvento.TipoEvento.CONFIRMACION_PAGO,
                     f'Pago confirmado del pedido {pago.pedido.folio}', pago.pedido)


#confirmar pago (transferencia, efectivo o tarjeta)
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
@require_POST
@transaction.atomic
def confirmar_pago_trans(request, pago_id):
    pago = get_object_or_404(Pago.objects.select_for_update(), pk=pago_id)

    if pago.pedido.estado == 'CANC':
        messages.error(request, 'El pedido esta cancelado')
    elif pago.medio_pago == 'TRAN' and pago.estado == 'VERI':
        confirmar_pago(request, pago)
        registrar_aviso_whatsapp(pago.pedido, AvisoWhatsApp.Evento.CONFIRMACION)
        messages.success(request, 'La transferencia fue confirmada correctamente')
    elif pago.medio_pago != 'TRAN' and pago.estado == 'PEND':
        confirmar_pago(request, pago)
        messages.success(request, 'El cobro fue confirmado correctamente')
    else:
        messages.error(request, 'Este pago no se puede confirmar')

    return redirect('historial_pedidos')


#rechazar una transferencia que no llego
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
@require_POST
@transaction.atomic
def rechazar_pago(request, pago_id):
    pago = get_object_or_404(Pago.objects.select_for_update(), pk=pago_id)

    if pago.medio_pago == 'TRAN' and pago.estado == 'VERI':
        pago.estado = 'RECH'
        pago.fecha_registro = timezone.now()
        pago.verificado_por = request.user
        pago.save()
        guardar_bitacora(request, BitacoraEvento.TipoEvento.RECHAZO_PAGO,
                         f'Transferencia rechazada del pedido {pago.pedido.folio}', pago.pedido)
        messages.success(request, 'La transferencia fue marcada como rechazada')
    else:
        messages.error(request, 'Solo se puede rechazar una transferencia en verificacion')

    return redirect('historial_pedidos')


#listar pedidos delivery
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO, Usuario.Rol.REPARTIDOR)
def lista_delivery(request):
    pedidos = Pedido.objects.filter(modalidad_entrega='DESP').exclude(
        estado__in=['ENTR', 'CANC']
    ).select_related('cliente', 'repartidor').order_by('fecha_creacion')
    puede_asignar = request.user.rol in (Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
    if puede_asignar:
        repartidores = Repartidor.objects.filter(activo=True).order_by('nombre_repartidor')
    else:
        repartidores = Repartidor.objects.none()
        pedidos = pedidos.filter(
            repartidor_id=request.user.repartidor_id, repartidor__activo=True
        ) if request.user.repartidor_id else pedidos.none()
    return render(request, 'pedidos/delivery.html', {
        'pedidos': pedidos,
        'repartidores': repartidores,
        'puede_asignar': puede_asignar,
    })


@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
@require_POST
@transaction.atomic
def asignar_repartidor(request, pedido_id):
    pedido = get_object_or_404(Pedido.objects.select_for_update(), pk=pedido_id)
    if pedido.modalidad_entrega != 'DESP' or pedido.estado in ('ENTR', 'CANC'):
        messages.error(request, 'Este pedido no admite asignación de reparto.')
        return redirect('lista_delivery')
    try:
        repartidor_id = int(request.POST.get('repartidor_id', ''))
    except ValueError:
        messages.error(request, 'Selecciona un repartidor válido.')
        return redirect('lista_delivery')
    repartidor = get_object_or_404(Repartidor.objects.select_for_update(), pk=repartidor_id, activo=True)
    if pedido.repartidor_id != repartidor.pk:
        pedido.repartidor = repartidor
        pedido.save(update_fields=['repartidor'])
        AsignacionDespacho.objects.create(
            pedido=pedido, repartidor=repartidor, asignado_por=request.user, estado_pedido=pedido.estado
        )
        messages.success(request, 'Repartidor asignado correctamente.')
    return redirect('lista_delivery')


#notificaciones
@rol_requerido(Usuario.Rol.DUENO, Usuario.Rol.CAJERO)
def notificaciones_pedidos(request):
    #consultamos los pedidos recientes
    pedidos = Pedido.objects.select_related('cliente').order_by('-fecha_creacion')[:50]
    folio = request.GET.get('folio', '').strip()
    pedido = None
    mensaje = ''
    mensaje_listo = ''
    telefono_whatsapp = ''
    #aqui buscamos el pedido seleccionado
    if folio:
        pedido = Pedido.objects.select_related('cliente').filter(folio=folio).first()

        if pedido:
            #ej: "1 × Completo italiano (sin tomate), 1 × Bebida 500 ml"
            lineas = []
            for producto in pedido.detalle.all():
                linea = f'{producto.cantidad} × {producto.nombre_producto}'
                if producto.personalizacion:
                    linea += f' ({producto.personalizacion})'
                lineas.append(linea)
            detalle = ', '.join(lineas)

            nombre = pedido.cliente.nombre.split(' ')[0] if pedido.cliente.nombre else ''
            mensaje = (
                f"Hola {nombre}, recibimos tu pedido {pedido.folio} en Sandwichs Atom's.\n\n"
                f'Detalle: {detalle}.\n\n'
                f'Te avisaremos cuando esté listo. ¡Gracias por preferirnos!'
            )
            if pedido.modalidad_entrega == 'DESP':
                mensaje_listo = f'Hola {nombre}, tu pedido {pedido.folio} ya está listo y pronto saldrá a despacho.'
            else:
                mensaje_listo = f'Hola {nombre}, tu pedido {pedido.folio} ya está listo. Puedes pasar a retirarlo al local.'

            #WhatsApp necesita el número solo con dígitos (ej: 56912345678)
            telefono_whatsapp = ''.join(c for c in pedido.cliente.telefono if c.isdigit())
        else:
            messages.error(request, 'No se encontró el pedido')
    return render(request, 'pedidos/notificaciones.html', {
        'pedidos': pedidos,
        'pedido': pedido,
        'folio': folio,
        'mensaje': mensaje,
        'mensaje_listo': mensaje_listo,
        'telefono_whatsapp': telefono_whatsapp,
    })

@require_POST
def agregar_carrito(request, producto_id):
    #no se reciben pedidos con el local cerrado
    if not local_abierto():
        messages.error(request, MENSAJE_CERRADO)
        return redirect('lista')

    #el producto y su categoria deben estar activos
    producto = get_object_or_404(Producto, pk=producto_id, activo=True, categoria__activa=True)
    try:
        cantidad = int(request.POST.get('cantidad', '1'))
        opcion_ids = sorted({int(valor) for valor in request.POST.getlist('opciones')})
    except ValueError:
        messages.error(request, 'Cantidad u opciones inválidas.')
        return redirect('lista')
    nota = request.POST.get('nota', '').strip()
    opciones = list(producto.opciones_activas.filter(pk__in=opcion_ids).order_by('pk'))
    if not 1 <= cantidad <= 20 or len(nota) > 200 or len(opciones) != len(opcion_ids):
        messages.error(request, 'Revisa la cantidad, la nota y las opciones seleccionadas.')
        return redirect('lista')

    #se revisa el stock (contando lo que ya esta en el carrito)
    carrito = request.session.get('carrito', [])
    en_carrito = 0
    for item in carrito:
        if item['producto_id'] == producto.pk:
            en_carrito += item['cantidad']
    if en_carrito + cantidad > producto.stock:
        messages.error(request, f'Solo quedan {producto.stock} unidades de {producto.nombre}')
        return redirect('lista')

    precio = producto.precio_base + sum(opcion.precio_extra for opcion in opciones)
    personalizacion = ', '.join(filter(None, [*[opcion.nombre for opcion in opciones], nota]))
    carrito = request.session.get('carrito', [])
    for item in carrito:
        if (item['producto_id'], item.get('opciones', []), item.get('nota', ''), item['precio_unitario']) == (
            producto.pk, opcion_ids, nota, precio,
        ):
            if item['cantidad'] + cantidad > 20:
                messages.error(request, 'El máximo es de 20 unidades por línea.')
                return redirect('ver_carrito')
            item['cantidad'] += cantidad
            item['subtotal'] = item['cantidad'] * precio
            break
    else:
        carrito.append({
            'producto_id': producto.pk, 'nombre_producto': producto.nombre, 'precio_unitario': precio,
            'cantidad': cantidad, 'personalizacion': personalizacion, 'subtotal': precio * cantidad,
            'opciones': opcion_ids, 'nota': nota,
        })
    _guardar_carrito(request, carrito)
    messages.success(request, 'Producto agregado al carrito.')
    return _volver(request)


@require_POST
def crear_pedido(request):
    datos = request.session.get('datos_entrega_pedido')
    carrito = request.session.get('carrito', [])

    if not datos or not carrito:
        messages.error(request, 'No hay datos de entrega o productos para crear el pedido.')
        return redirect('lista')

    #no se reciben pedidos con el local cerrado
    if not local_abierto():
        messages.error(request, MENSAJE_CERRADO)
        return redirect('ver_carrito')

    with transaction.atomic():
        subtotal = 0
        productos_validos = []
        unidades = {}  #cuantas unidades se piden de cada producto
        cambio_precio = False

        for item in carrito:
            producto = Producto.objects.select_for_update().filter(
                pk=item.get('producto_id'),
                activo=True,
                categoria__activa=True
            ).first()

            if producto is None:
                messages.error(request, 'Uno de los productos del carrito ya no está disponible.')
                return redirect('ver_carrito')

            #se vuelve a calcular el precio con los valores de hoy
            opciones = producto.opciones_activas.filter(pk__in=item.get('opciones', []))
            if opciones.count() != len(item.get('opciones', [])):
                messages.error(request, f'Una opcion de {producto.nombre} ya no esta disponible. Vuelve a agregarlo.')
                return redirect('ver_carrito')

            precio = producto.precio_base
            for opcion in opciones:
                precio += opcion.precio_extra

            if precio != item['precio_unitario']:
                item['precio_unitario'] = precio
                item['subtotal'] = precio * item['cantidad']
                cambio_precio = True

            cantidad = int(item.get('cantidad', 1))
            subtotal += precio * cantidad
            productos_validos.append((item, producto, cantidad, precio))
            unidades[producto.pk] = unidades.get(producto.pk, 0) + cantidad

        #si un precio cambio, el cliente debe revisar su carrito
        if cambio_precio:
            _guardar_carrito(request, carrito)
            messages.warning(request, 'Algunos precios cambiaron. Revisa tu carrito.')
            return redirect('ver_carrito')

        #se revisa que haya stock suficiente
        for item, producto, cantidad, precio in productos_validos:
            if unidades[producto.pk] > producto.stock:
                messages.error(request, f'Solo quedan {producto.stock} unidades de {producto.nombre}')
                return redirect('ver_carrito')

        #el costo del despacho se calcula con la hora en que se confirma el pedido
        if datos.get('modalidad_entrega') == 'DESPACHO':
            modalidad = 'DESP'
            direccion = datos.get('direccion', '') + ', ' + datos.get('comuna', '')
            costo_despacho = costo_despacho_actual()
        else:
            modalidad = 'LOCA'
            direccion = ''
            costo_despacho = 0
        total = subtotal + costo_despacho

        cliente = Cliente.objects.create(
            nombre=datos.get('nombre_cliente', ''),
            telefono=datos.get('telefono', ''),
            correo=''
        )

        pedido = Pedido.objects.create(
            cliente=cliente,
            origen='WEB',
            modalidad_entrega=modalidad,
            direccion_entrega=direccion,
            referencia=datos.get('referencia', ''),
            observaciones=datos.get('observaciones', ''),
            costo_despacho=costo_despacho,
            total=total
        )

        for item, producto, cantidad, precio in productos_validos:
            DetallePedido.objects.create(
                pedido=pedido,
                producto=producto,
                nombre_producto=producto.nombre,
                precio_unitario=precio,
                cantidad=cantidad,
                personalizacion=item.get('personalizacion', '')
            )

        #se descuenta el stock
        for producto_id in unidades:
            producto = Producto.objects.get(pk=producto_id)
            producto.stock = producto.stock - unidades[producto_id]
            producto.save()

    request.session['pedidos_checkout'] = [*request.session.get('pedidos_checkout', []), pedido.pk][-20:]
    request.session['carrito'] = []
    request.session.pop('cantidad_carrito', None)
    request.session.pop('datos_entrega_pedido', None)
    request.session.pop('subtotal_carrito', None)

    messages.success(request, 'Tu pedido fue creado correctamente.')
    return redirect('seleccionar_pago', pedido_id=pedido.id)

# ---------- Carrito (guardado en la sesión) ----------
# Cada línea del carrito es un diccionario dentro de request.session['carrito'].
# Para +, - y eliminar se usa la posición de la línea en la lista (0, 1, 2...).

MAXIMO_POR_LINEA = 20


def _guardar_carrito(request, carrito):
    """Guarda el carrito en la sesión y actualiza el contador del botón."""
    request.session['carrito'] = carrito
    request.session['cantidad_carrito'] = sum(item['cantidad'] for item in carrito)
    # Si el carrito cambia, los datos de entrega guardados ya no son válidos (el total cambió)
    request.session.pop('datos_entrega_pedido', None)


def _volver(request):
    """Vuelve a la página desde donde se hizo la acción (panel lateral o página del carrito)."""
    destino = request.POST.get('next', '')
    if destino and url_has_allowed_host_and_scheme(
        destino, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    ):
        return redirect(destino)
    return redirect('ver_carrito')


def ver_carrito(request):
    carrito = request.session.get('carrito', [])
    return render(request, 'pedidos/ver_carrito.html', {
        'items': carrito,
        'total': sum(item['subtotal'] for item in carrito),
        'maximo_por_linea': MAXIMO_POR_LINEA,
    })


@require_POST
def incrementar_item(request, item_id):
    carrito = request.session.get('carrito', [])
    if 0 <= item_id < len(carrito):
        item = carrito[item_id]
        if item['cantidad'] < MAXIMO_POR_LINEA:
            item['cantidad'] += 1
            item['subtotal'] = item['cantidad'] * item['precio_unitario']
            _guardar_carrito(request, carrito)
        else:
            messages.warning(request, f'El máximo es de {MAXIMO_POR_LINEA} unidades por línea.')
    return _volver(request)


@require_POST
def disminuir_item(request, item_id):
    carrito = request.session.get('carrito', [])
    if 0 <= item_id < len(carrito):
        item = carrito[item_id]
        if item['cantidad'] > 1:
            item['cantidad'] -= 1
            item['subtotal'] = item['cantidad'] * item['precio_unitario']
        else:
            # Si estaba en 1, el "-" quita el producto del carrito
            carrito.pop(item_id)
        _guardar_carrito(request, carrito)
    return _volver(request)


@require_POST
def eliminar_item(request, item_id):
    carrito = request.session.get('carrito', [])
    if 0 <= item_id < len(carrito):
        eliminado = carrito.pop(item_id)
        _guardar_carrito(request, carrito)
        messages.info(request, f"Se quitó '{eliminado['nombre_producto']}' del carrito.")
    return _volver(request)
