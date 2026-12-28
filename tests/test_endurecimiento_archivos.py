"""Guardas contra cuerpos ilimitados y PNG corruptos (S-11)."""

from __future__ import annotations

import base64
import json
from collections.abc import Iterator
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.modules.media.domain.errores import ImagenInvalidaError
from app.modules.media.domain.validacion import TAMANO_MAXIMO_BYTES, validar_imagen
from app.shared.security.http import LIMITE_CUERPO_DE_SUBIDA
from tests import imagenes
from tests.eventos_lambda import evento_http_api_v2

#: Lo que admite una invocacion sincrona de Lambda, con el evento entero.
MAXIMO_DE_LAMBDA = 6 * 1024 * 1024
#: Lo que admite API Gateway entre la linea de peticion y todas las cabeceras.
MAXIMO_DE_CABECERAS = 10_240


def test_png_con_crc_incorrecto_se_rechaza_aunque_sus_pixeles_decodifiquen() -> None:
    original = imagenes.png(ancho=8, alto=8)
    posicion = original.index(b"IDAT")
    longitud = int.from_bytes(original[posicion - 4 : posicion], "big")
    crc = posicion + 4 + longitud
    corrupto = original[:crc] + bytes([original[crc] ^ 1]) + original[crc + 1 :]
    # Control positivo: el decoder actual carga los pixeles sin mirar ese CRC.
    with Image.open(BytesIO(corrupto)) as imagen:
        imagen.load()
        assert imagen.size == (8, 8)
    with pytest.raises(ImagenInvalidaError):
        validar_imagen(corrupto)


def test_el_mayor_cuerpo_admitido_cabe_en_una_invocacion_de_lambda() -> None:
    """API Gateway entrega el archivo en base64, que ocupa un tercio mas (DH-033-12).

    Si no cupiera, la peticion nunca llegaria al backend y el panel solo veria un
    fallo de red. El margen incluye las cabeceras mas grandes que admite el gateway.
    """
    assert LIMITE_CUERPO_DE_SUBIDA == TAMANO_MAXIMO_BYTES + 64 * 1024
    evento = evento_http_api_v2(
        metodo="POST",
        ruta="/api/v1/admin/media",
        cabeceras={"content-type": "multipart/form-data; boundary=" + "x" * MAXIMO_DE_CABECERAS},
        cuerpo=base64.b64encode(bytes(LIMITE_CUERPO_DE_SUBIDA)).decode("ascii"),
    )

    assert len(json.dumps(evento).encode("utf-8")) < MAXIMO_DE_LAMBDA


@pytest.mark.parametrize("con_longitud", [True, False])
def test_cuerpo_de_subida_excesivo_se_rechaza_antes_de_parsear(
    client: TestClient, con_longitud: bool
) -> None:
    limite = TAMANO_MAXIMO_BYTES + 64 * 1024

    def fragmentos() -> Iterator[bytes]:
        for _ in range(6):
            yield b"x" * (1024 * 1024)

    headers = {"Content-Type": "multipart/form-data; boundary=prueba018"}
    if con_longitud:
        headers["Content-Length"] = str(limite + 1)
    respuesta = client.post("/api/v1/admin/media", content=fragmentos(), headers=headers)
    assert respuesta.status_code == 413
    assert respuesta.json()["error"]["request_id"] == respuesta.headers["x-request-id"]
    assert respuesta.headers.get("cache-control") == "no-store"
