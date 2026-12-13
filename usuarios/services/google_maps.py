import json
import urllib.request
import urllib.error
from django.conf import settings

def validar_direccion_google(direccion):
    api_key = settings.GOOGLE_MAPS_API_KEY

    if not api_key:
        raise ValueError("No está configurada la clave de Google Maps.")

    url = (
        "https://addressvalidation.googleapis.com/v1:validateAddress"
        f"?key={api_key}"
    )

    datos = {
        "address": {
            "regionCode": "CL",
            "addressLines": [direccion]
        }
    }

    contenido = json.dumps(datos).encode("utf-8")
    solicitud = urllib.request.Request(url, data=contenido, headers={"Content-Type": "application/json"},
                                       method="POST")

    try:
        with urllib.request.urlopen(solicitud, timeout=15) as respuesta:
            resultado = json.loads(respuesta.read().decode("utf-8")).get("result", {})

            informacion = resultado
            veredicto = resultado.get("verdict", {})
            geocode = resultado.get("geocode", {})
            ubicacion = geocode.get("location", {})
            direccion_valida = veredicto.get("addressComplete", False)

        return {
            "valida": direccion_valida,
            "direccion": informacion.get("address", {}).get("formattedAddress", ""),
            "latitud": ubicacion.get("latitude"),
            "longitud": ubicacion.get("longitude"),
            "nivel_validacion": veredicto.get("validationGranularity", "")
        }
    except urllib.error.HTTPError as error:
        detalle = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Google rechazó la solicitud ({error.code}). {detalle}") from error
    except urllib.error.URLError as error:
        raise RuntimeError("No fue posible conectar con Google Maps") from error

