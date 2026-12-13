from django import forms
from .models import Categoria, Producto, OpcionPersonalizacion

class CategoriaForm(forms.ModelForm):
    class Meta:
        model = Categoria
        fields = ['nombre', 'activa']

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre'].strip()
        #no se aceptan nombres repetidos, aunque cambien mayusculas ("Bebidas" y "bebidas")
        repetida = Categoria.objects.filter(nombre__iexact=nombre).exclude(pk=self.instance.pk)
        if repetida.exists():
            raise forms.ValidationError('Ya existe una categoría con ese nombre.')
        return nombre

class ProductoForm(forms.ModelForm):
    class Meta:
        model = Producto
        fields = ['nombre', 'descripcion', 'precio_base', 'imagen', 'categoria', 'stock', 'activo', 'destacado']

    def clean_nombre(self):
        nombre = self.cleaned_data['nombre'].strip()
        repetido = Producto.objects.filter(nombre__iexact=nombre).exclude(pk=self.instance.pk)
        if repetido.exists():
            raise forms.ValidationError('Ya existe un producto con ese nombre.')
        return nombre

    def clean_precio_base(self):
        precio = self.cleaned_data['precio_base']
        if precio < 100:
            raise forms.ValidationError('El precio debe ser de al menos $100.')
        return precio

    def clean_imagen(self):
        imagen = self.cleaned_data.get('imagen')
        #solo se revisa si se subio una imagen nueva
        if imagen and hasattr(imagen, 'content_type'):
            if imagen.size > 2 * 1024 * 1024:
                raise forms.ValidationError('La imagen no puede pesar más de 2 MB.')
            nombre_archivo = imagen.name.lower()
            if not (nombre_archivo.endswith('.jpg') or nombre_archivo.endswith('.jpeg')
                    or nombre_archivo.endswith('.png') or nombre_archivo.endswith('.webp')):
                raise forms.ValidationError('La imagen debe ser JPG, PNG o WEBP.')
        return imagen

class OpcionPersonalizacionForm(forms.ModelForm):
    class Meta:
        model = OpcionPersonalizacion
        fields = ['nombre', 'tipo', 'precio_extra', 'activa', 'productos']

    def clean_precio_extra(self):
        precio = self.cleaned_data['precio_extra']
        if precio > 5000:
            raise forms.ValidationError('El precio extra no puede ser mayor a $5.000. Revisa si está bien escrito.')
        return precio
