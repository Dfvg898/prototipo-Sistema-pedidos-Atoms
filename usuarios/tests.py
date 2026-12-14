from django.test import TestCase
from django.urls import reverse
from .models import Usuario, Repartidor, BitacoraEvento
from .views import (
    MENSAJE_ERROR_GENERICO,
    EXPIRACION_SESION_CAJERO_SEG,
    EXPIRACION_SESION_REPARTIDOR_SEG,
)


class ProteccionDuenoAdminTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.dueno = Usuario.objects.create_superuser(correo="admin@example.test", nombre="Dueño")
        cls.cajero = Usuario.objects.create_user(
            correo="cajero@example.test", nombre="Cajero", rol=Usuario.Rol.CAJERO,
        )

    def setUp(self):
        self.client.force_login(self.dueno)

    def test_campos_criticos_propios_son_de_solo_lectura(self):
        response = self.client.get(reverse("admin:usuarios_usuario_change", args=[self.dueno.pk]))

        self.assertEqual(response.status_code, 200)
        formulario = response.context["adminform"]
        for campo in ("activo", "rol", "is_staff", "is_superuser"):
            with self.subTest(campo=campo):
                self.assertIn(campo, formulario.readonly_fields)
                self.assertNotIn(campo, formulario.form.fields)

    def test_post_del_admin_ignora_cambios_en_campos_criticos_propios(self):
        url = reverse("admin:usuarios_usuario_change", args=[self.dueno.pk])
        response = self.client.post(url, {
            "correo": self.dueno.correo,
            "nombre": "Dueño actualizado",
            "intentos_fallidos": 0,
            "activo": "",
            "rol": Usuario.Rol.CAJERO,
            "is_staff": "",
            "is_superuser": "",
            "_save": "Guardar",
        })

        self.assertRedirects(response, reverse("admin:usuarios_usuario_changelist"))
        self.dueno.refresh_from_db()
        self.assertEqual(self.dueno.nombre, "Dueño actualizado")
        self.assertEqual(self.dueno.rol, Usuario.Rol.DUENO)
        self.assertTrue(self.dueno.activo)
        self.assertTrue(self.dueno.is_staff)
        self.assertTrue(self.dueno.is_superuser)

    def test_admin_impide_eliminar_cuenta_propia(self):
        url = reverse("admin:usuarios_usuario_delete", args=[self.dueno.pk])

        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertEqual(self.client.post(url, {"post": "yes"}).status_code, 403)
        self.assertTrue(Usuario.objects.filter(pk=self.dueno.pk).exists())

    def test_admin_desactiva_eliminacion_masiva(self):
        url = reverse("admin:usuarios_usuario_changelist")
        response = self.client.get(url)

        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["action_form"])
        self.client.post(url, {
            "action": "delete_selected",
            "_selected_action": [self.dueno.pk, self.cajero.pk],
            "post": "yes",
        })
        self.assertEqual(Usuario.objects.filter(pk__in=[self.dueno.pk, self.cajero.pk]).count(), 2)

    def test_dueno_puede_editar_otra_cuenta_en_admin(self):
        url = reverse("admin:usuarios_usuario_change", args=[self.cajero.pk])
        response = self.client.post(url, {
            "correo": self.cajero.correo,
            "nombre": "Otra cuenta actualizada",
            "intentos_fallidos": 0,
            "rol": Usuario.Rol.DUENO,
            "is_staff": "on",
            "is_superuser": "on",
            "_save": "Guardar",
        })

        self.assertRedirects(response, reverse("admin:usuarios_usuario_changelist"))
        self.cajero.refresh_from_db()
        self.assertEqual(self.cajero.nombre, "Otra cuenta actualizada")
        self.assertEqual(self.cajero.rol, Usuario.Rol.DUENO)
        self.assertFalse(self.cajero.activo)
        self.assertTrue(self.cajero.is_staff)
        self.assertTrue(self.cajero.is_superuser)

    def test_vistas_de_negocio_conservan_proteccion_de_cuenta_propia(self):
        for nombre_ruta in ("usuarios_personal_estado", "usuarios_personal_eliminar"):
            with self.subTest(ruta=nombre_ruta):
                response = self.client.post(reverse(nombre_ruta, args=[self.dueno.pk]))
                self.assertRedirects(response, reverse("usuarios_personal"))
                self.dueno.refresh_from_db()
                self.assertTrue(self.dueno.activo)


class AutenticacionYSeguridadHUTests(TestCase):
    def setUp(self):
        self.password = "ClaveSeguraAtoms2026!"
        self.dueno = Usuario.objects.create_user(
            correo="dueno@atoms.cl",
            nombre="Dueño Atoms",
            password=self.password,
            rol=Usuario.Rol.DUENO,
        )
        self.cajero = Usuario.objects.create_user(
            correo="cajero@atoms.cl",
            nombre="Juan Cajero",
            password=self.password,
            rol=Usuario.Rol.CAJERO,
        )
        self.repartidor_perfil = Repartidor.objects.create(
            nombre_repartidor="Pedro Repartidor",
            telefono="+56911112222",
        )
        self.repartidor = Usuario.objects.create_user(
            correo="repartidor@atoms.cl",
            nombre="Pedro Repartidor",
            password=self.password,
            rol=Usuario.Rol.REPARTIDOR,
            repartidor=self.repartidor_perfil,
        )

    def test_hu21_login_exitoso_expiracion_cajero_30_min(self):
        response = self.client.post(
            reverse("login"),
            {"correo": "cajero@atoms.cl", "password": self.password},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session.get_expiry_age(), EXPIRACION_SESION_CAJERO_SEG)
        self.assertTrue(
            BitacoraEvento.objects.filter(
                usuario=self.cajero,
                tipo=BitacoraEvento.TipoEvento.LOGIN_EXITOSO,
            ).exists()
        )

    def test_hu21_login_exitoso_expiracion_repartidor_60_min(self):
        response = self.client.post(
            reverse("login"),
            {"correo": "repartidor@atoms.cl", "password": self.password},
        )
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.session.get_expiry_age(), EXPIRACION_SESION_REPARTIDOR_SEG)

    def test_hu21_bloqueo_fuerza_bruta_tras_5_intentos_fallidos(self):
        for _ in range(5):
            response = self.client.post(
                reverse("login"),
                {"correo": "cajero@atoms.cl", "password": "ClaveIncorrecta123"},
            )
            self.assertContains(response, MENSAJE_ERROR_GENERICO)

        self.cajero.refresh_from_db()
        self.assertEqual(self.cajero.intentos_fallidos, 5)
        self.assertTrue(self.cajero.esta_bloqueado())

        response_bloqueado = self.client.post(
            reverse("login"),
            {"correo": "cajero@atoms.cl", "password": self.password},
        )
        self.assertEqual(response_bloqueado.status_code, 200)
        self.assertContains(response_bloqueado, MENSAJE_ERROR_GENERICO)

    def test_hu20_acceso_denegado_403_a_rol_no_autorizado(self):
        self.client.force_login(self.repartidor)
        response = self.client.get(reverse("usuarios_personal"))
        self.assertEqual(response.status_code, 403)
        self.assertTrue(
            BitacoraEvento.objects.filter(
                usuario=self.repartidor,
                tipo=BitacoraEvento.TipoEvento.ACCESO_DENEGADO,
            ).exists()
        )

    def test_hu20_dueno_puede_gestionar_personal_repartidores_y_bitacora(self):
        self.client.force_login(self.dueno)

        res_personal = self.client.get(reverse("usuarios_personal"))
        self.assertEqual(res_personal.status_code, 200)

        res_crear = self.client.post(
            reverse("usuarios_personal_crear"),
            {
                "nombre": "Nuevo Cajero",
                "correo": "nuevo@atoms.cl",
                "rol": Usuario.Rol.CAJERO,
                "activo": True,
                "password": "ClaveSeguraNueva2026!",
            },
        )
        self.assertEqual(res_crear.status_code, 302)
        self.assertTrue(Usuario.objects.filter(correo="nuevo@atoms.cl").exists())

        res_bitacora = self.client.get(reverse("usuarios_bitacora"))
        self.assertEqual(res_bitacora.status_code, 200)

    def test_dueno_no_puede_eliminar_perfil_vinculado(self):
        self.client.force_login(self.dueno)
        url = reverse("usuarios_repartidores_eliminar", args=[self.repartidor_perfil.pk])

        response = self.client.post(url, follow=True)

        self.assertRedirects(response, reverse("usuarios_repartidores"))
        self.assertContains(response, "No se puede eliminar un perfil vinculado a una cuenta")
        self.assertNotContains(response, url)
        self.assertTrue(Repartidor.objects.filter(pk=self.repartidor_perfil.pk).exists())
        self.repartidor.refresh_from_db()
        self.assertEqual(self.repartidor.repartidor_id, self.repartidor_perfil.pk)

    def test_dueno_puede_eliminar_perfil_sin_cuenta(self):
        self.client.force_login(self.dueno)
        perfil = Repartidor.objects.create(nombre_repartidor="Reparto externo")
        url = reverse("usuarios_repartidores_eliminar", args=[perfil.pk])
        self.assertContains(self.client.get(reverse("usuarios_repartidores")), url)

        response = self.client.post(url, follow=True)

        self.assertRedirects(response, reverse("usuarios_repartidores"))
        self.assertContains(response, "Reparto externo")
        self.assertFalse(Repartidor.objects.filter(pk=perfil.pk).exists())

    def test_eliminar_perfil_exige_dueno_y_post(self):
        perfil = Repartidor.objects.create(nombre_repartidor="Reparto externo")
        url = reverse("usuarios_repartidores_eliminar", args=[perfil.pk])

        self.client.force_login(self.cajero)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.client.force_login(self.dueno)
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertTrue(Repartidor.objects.filter(pk=perfil.pk).exists())

    def test_hu05_hu07_hu08_hu27_datos_entrega_retiro_sin_direccion(self):
        response = self.client.post(
            reverse("datos_entrega"),
            {
                "nombre_cliente": "Camila Rojas",
                "telefono": "+56 9 1234 5678",
                "modalidad_entrega": "RETIRO",
                "direccion": "",
                "referencia": "",
                "observaciones": "Sin mayonesa y cortar en dos",
            },
        )
        self.assertEqual(response.status_code, 302)
        datos = self.client.session.get("datos_entrega_pedido")
        self.assertIsNotNone(datos)
        self.assertEqual(datos["nombre_cliente"], "Camila Rojas")
        self.assertEqual(datos["modalidad_entrega"], "RETIRO")
        self.assertEqual(datos["costo_despacho"], 0)
        self.assertEqual(datos["observaciones"], "Sin mayonesa y cortar en dos")

    def test_hu05_hu07_hu08_datos_entrega_despacho_calcula_costo(self):
        response = self.client.post(
            reverse("datos_entrega"),
            {
                "nombre_cliente": "Camila Rojas",
                "telefono": "+56 9 1234 5678",
                "modalidad_entrega": "DESPACHO",
                "direccion": "Av. Principal 1234",
                "referencia": "Casa azul frente a la plaza",
                "observaciones": "Tocar timbre",
            },
        )
        self.assertEqual(response.status_code, 302)
        datos = self.client.session.get("datos_entrega_pedido")
        self.assertEqual(datos["modalidad_entrega"], "DESPACHO")
        self.assertEqual(datos["direccion"], "Av. Principal 1234")
        self.assertEqual(datos["costo_despacho"], 2000)

    def test_hu06_hu08_bloquea_despacho_sin_direccion_y_marca_rojo(self):
        response = self.client.post(
            reverse("datos_entrega"),
            {
                "nombre_cliente": "Camila Rojas",
                "telefono": "",
                "modalidad_entrega": "DESPACHO",
                "direccion": "",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "is-invalid")
        self.assertContains(
            response,
            "La dirección de entrega es obligatoria cuando eliges despacho a domicilio.",
        )
