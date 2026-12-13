from django import forms
from django.contrib.auth.password_validation import validate_password
from django.utils import timezone
from .models import Usuario, Repartidor


#el costo del delivery depende de la hora (hora de Chile)
HORA_TARIFA_NOCHE = 22
COSTO_DESPACHO_DIA = 3000
COSTO_DESPACHO_NOCHE = 3500


def costo_despacho_actual():
    hora_actual = timezone.localtime().hour
    #de 22:00 hasta el cierre (02:00) se cobra la tarifa de noche
    if hora_actual >= HORA_TARIFA_NOCHE or hora_actual < 6:
        return COSTO_DESPACHO_NOCHE
    return COSTO_DESPACHO_DIA


class LoginPersonalForm(forms.Form):
    correo = forms.EmailField(
        max_length=150,
        label="Correo electrónico",
        widget=forms.EmailInput(
            attrs={
                "id": "usuario",
                "class": "form-control",
                "placeholder": "ejemplo@sandwichsatoms.cl",
                "autocomplete": "username",
                "required": True,
            }
        ),
    )
    password = forms.CharField(
        max_length=128,
        label="Contraseña",
        widget=forms.PasswordInput(
            attrs={
                "id": "contrasena",
                "class": "form-control",
                "placeholder": "Ingresa tu contraseña",
                "autocomplete": "current-password",
                "required": True,
            }
        ),
    )

    def clean_correo(self):
        return self.cleaned_data["correo"].strip().lower()


class UsuarioCrearForm(forms.ModelForm):
    password = forms.CharField(
        max_length=128,
        label="Contraseña inicial (mín. 10 caracteres)",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = Usuario
        fields = ["nombre", "correo", "rol", "repartidor", "activo", "password"]

    def clean_correo(self):
        return self.cleaned_data["correo"].strip().lower()

    def clean_password(self):
        password = self.cleaned_data.get("password")
        if password:
            validate_password(password)
        return password

    def save(self, commit=True):
        usuario = super().save(commit=False)
        usuario.set_password(self.cleaned_data["password"])
        usuario.is_staff = usuario.rol == Usuario.Rol.DUENO
        if commit:
            usuario.save()
        return usuario


class UsuarioEditarForm(forms.ModelForm):
    nueva_password = forms.CharField(
        max_length=128,
        required=False,
        label="Nueva contraseña (dejar en blanco para mantener la actual)",
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )

    class Meta:
        model = Usuario
        fields = ["nombre", "correo", "rol", "repartidor", "activo", "nueva_password"]

    def clean_correo(self):
        return self.cleaned_data["correo"].strip().lower()

    def clean_nueva_password(self):
        password = self.cleaned_data.get("nueva_password")
        if password:
            validate_password(password, self.instance)
        return password

    def save(self, commit=True):
        usuario = super().save(commit=False)
        nueva_password = self.cleaned_data.get("nueva_password")
        if nueva_password:
            usuario.set_password(nueva_password)
        usuario.is_staff = usuario.rol == Usuario.Rol.DUENO
        if commit:
            usuario.save()
        return usuario


class RepartidorForm(forms.ModelForm):
    class Meta:
        model = Repartidor
        fields = ["nombre_repartidor", "telefono", "activo"]

    def clean_telefono(self):
        telefono = self.cleaned_data.get("telefono", "").strip()
        #el telefono es opcional, pero si se escribe debe ser valido
        if telefono:
            validar_telefono(telefono)
        return telefono


#revisa que sea un celular chileno: 9 XXXX XXXX (el +56 es opcional)
def validar_telefono(telefono):
    numero = telefono.replace(" ", "").replace("-", "").replace("+", "")
    if numero.startswith("56"):
        numero = numero[2:]
    if len(numero) != 9 or not numero.isdigit() or not numero.startswith("9"):
        raise forms.ValidationError("Ingresa un celular válido, por ejemplo +56 9 1234 5678.")
    #no se aceptan numeros repetidos como 9 1111 1111
    if numero[1:] == numero[1] * 8:
        raise forms.ValidationError("Ingresa un celular válido, por ejemplo +56 9 1234 5678.")


class DatosEntregaCheckoutForm(forms.Form):
    MODALIDAD_RETIRO = "RETIRO"
    MODALIDAD_DESPACHO = "DESPACHO"
    MODALIDADES = [
        (MODALIDAD_RETIRO, "Retiro en local"),
        (MODALIDAD_DESPACHO, "Despacho a domicilio"),
    ]
    #comunas donde se despacha
    COMUNAS_DESPACHO = ["Arica"]
    OPCIONES_COMUNA = [("", "Selecciona tu comuna")]
    for nombre_comuna in COMUNAS_DESPACHO:
        OPCIONES_COMUNA.append((nombre_comuna, nombre_comuna))

    nombre_cliente = forms.CharField(
        max_length=100,
        required=True,
        label="Nombre completo *",
        error_messages={"required": "El nombre completo es obligatorio."},
        widget=forms.TextInput(
            attrs={
                "id": "nombre",
                "class": "form-control",
                "placeholder": "Ej. Camila Rojas",
            }
        ),
    )
    telefono = forms.CharField(
        max_length=20,
        required=True,
        validators=[validar_telefono],
        label="Teléfono de contacto *",
        error_messages={"required": "El teléfono de contacto es obligatorio."},
        widget=forms.TextInput(
            attrs={
                "id": "telefono",
                "type": "tel",
                "class": "form-control",
                "placeholder": "+56 9 1234 5678",
            }
        ),
    )
    modalidad_entrega = forms.ChoiceField(
        choices=MODALIDADES,
        initial=MODALIDAD_RETIRO,
        required=True,
        error_messages={"required": "Debes seleccionar una modalidad de entrega."},
    )
    direccion = forms.CharField(
        max_length=200,
        required=False,
        label="Dirección de entrega *",
        widget=forms.TextInput(
            attrs={
                "id": "direccion",
                "class": "form-control",
                "placeholder": "Calle, número y sector",
            }
        ),
    )
    comuna = forms.ChoiceField(
        choices=OPCIONES_COMUNA,
        required=False,
        label="Comuna *",
        widget=forms.Select(attrs={"id": "comuna", "class": "form-select"}),
    )
    referencia = forms.CharField(
        max_length=200,
        required=False,
        label="Referencia de la dirección",
        widget=forms.TextInput(
            attrs={
                "id": "referencia",
                "class": "form-control",
                "placeholder": "Ej. Casa azul, frente a la plaza",
            }
        ),
    )
    observaciones = forms.CharField(
        max_length=250,
        required=False,
        label="Observaciones o comentarios especiales del pedido",
        widget=forms.Textarea(
            attrs={
                "id": "indicaciones",
                "class": "form-control",
                "rows": 3,
                "maxlength": 250,
                "placeholder": "Ej. Sin mayonesa en el segundo sándwich, cortar en mitades, tocar timbre fuerte...",
            }
        ),
    )

    def clean_nombre_cliente(self):
        valor = self.cleaned_data.get("nombre_cliente", "").strip()
        if not valor:
            raise forms.ValidationError("El nombre completo es obligatorio.")
        #el nombre solo puede tener letras, espacios, guiones o apostrofes
        solo_letras = valor.replace(" ", "").replace("-", "").replace("'", "")
        if not solo_letras.isalpha() or len(solo_letras) < 3:
            raise forms.ValidationError("El nombre solo puede tener letras.")
        return valor

    def clean_telefono(self):
        return self.cleaned_data.get("telefono", "").strip()

    def clean_observaciones(self):
        return self.cleaned_data.get("observaciones", "").strip()

    def clean(self):
        cleaned_data = super().clean()
        modalidad = cleaned_data.get("modalidad_entrega")
        direccion = (cleaned_data.get("direccion") or "").strip()
        referencia = (cleaned_data.get("referencia") or "").strip()
        comuna = cleaned_data.get("comuna")

        if modalidad == self.MODALIDAD_DESPACHO:
            if not direccion:
                self.add_error(
                    "direccion",
                    "La dirección de entrega es obligatoria cuando eliges despacho a domicilio.",
                )
            else:
                #la direccion debe tener nombre de calle y numero
                tiene_numero = False
                for caracter in direccion:
                    if caracter.isdigit():
                        tiene_numero = True
                if len(direccion) < 6 or not tiene_numero:
                    self.add_error("direccion", "Escribe la calle y el número, por ejemplo: Av. Prat 1234.")
            #solo se despacha a las comunas de la lista
            if comuna not in self.COMUNAS_DESPACHO:
                self.add_error("comuna", "Solo despachamos a las comunas de la lista.")
            cleaned_data["costo_despacho"] = costo_despacho_actual()
            cleaned_data["direccion"] = direccion
            cleaned_data["referencia"] = referencia
        else:
            cleaned_data["direccion"] = ""
            cleaned_data["comuna"] = ""
            cleaned_data["referencia"] = ""
            cleaned_data["costo_despacho"] = 0

        for field_name in self.errors:
            if field_name in self.fields:
                clases = self.fields[field_name].widget.attrs.get("class", "form-control")
                if "is-invalid" not in clases:
                    self.fields[field_name].widget.attrs["class"] = f"{clases} is-invalid"

        return cleaned_data
