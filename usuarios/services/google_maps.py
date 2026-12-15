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

    solicitud = urllib.request.Request(
        url,
        data=json.dumps(datos).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(solicitud, timeout=15) as respuesta:
            respuesta_json = json.loads(
                respuesta.read().decode("utf-8"))

        resultado = respuesta_json.get("result", {})
        veredicto = resultado.get("verdict", {})
        direccion_validada = resultado.get("address", {})
        direccion_postal = direccion_validada.get("postalAddress", {})
        geocode = resultado.get("geocode", {})
        ubicacion = geocode.get("location", {})
        granularidad = veredicto.get("validationGranularity", "")
        direccion_precisa = granularidad in {
            "PREMISE",
            "SUB_PREMISE"}

        return {
            "valida": (
                veredicto.get("addressComplete", False)
                and direccion_precisa),
            "direccion": direccion_validada.get(
                "formattedAddress",
                ""),
            "ciudad": direccion_postal.get("locality", "").strip(),
            "pais": direccion_postal.get("regionCode", "").strip(),
            "latitud": ubicacion.get("latitude"),
            "longitud": ubicacion.get("longitude"),
            "nivel_validacion": granularidad}
    except urllib.error.HTTPError as error:
        detalle = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Google rechazó la solicitud ({error.code}). {detalle}"
        ) from error
    except urllib.error.URLError as error:
        raise RuntimeError(
            "No fue posible conectar con Google Maps."
        ) from error
    except json.JSONDecodeError as error:
        raise RuntimeError(
            "Google Maps devolvió una respuesta que no se pudo leer."
        ) from error

