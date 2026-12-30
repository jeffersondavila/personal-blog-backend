"""D-09 y la direccion del cliente detras de API Gateway (`Task/033`, R-46).

Recorre el camino del producto: evento HTTP API v2, adaptador Mangum, FastAPI y
el limite de accesos y la auditoria en PostgreSQL real. Los intentos usan un
correo que no existe para aislar el limite por origen del bloqueo de cuenta.

Las letras son los casos de `task033-api-gateway-design.md` seccion 7. Los casos
c, e y g son **controles**: fijan que ocurre con una configuracion equivocada, que
es lo que justifica los 0 saltos de produccion. Si uno cambiara de resultado,
habria que revisar esa decision.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.audit.infrastructure.models import AuditEvent
from app.modules.authentication.infrastructure.models import LoginRateLimit
from app.shared.configuration import Settings
from tests.eventos_lambda import evento_con_json, invocar
from tests.integration.datos_de_autenticacion import CONTRASENA, CORREO, administrador

pytestmark = pytest.mark.integration

ACCESO = "/api/v1/admin/auth/login"
LIMITE = 10
CLIENTE = "203.0.113.42"
PROPIETARIO = "203.0.113.99"
CDN = "192.0.2.10"

type FabricaDeHandler = Callable[[int], Any]


@pytest.fixture
def handler_con_saltos(database_settings: Settings, sesion_de_pruebas: Session) -> FabricaDeHandler:
    """Handler de Lambda sobre la transaccion de la prueba, con los saltos indicados."""
    from app.lambda_handler import crear_handler
    from app.main import create_app
    from app.shared.database import get_session

    def _crear(saltos: int) -> Any:
        ajustes = database_settings.model_copy(update={"trusted_proxy_hop_count": saltos})
        aplicacion = create_app(settings=ajustes)
        aplicacion.dependency_overrides[get_session] = lambda: sesion_de_pruebas
        return crear_handler(aplicacion)

    return _crear


def _intentar(
    handler: Any,
    origen: str,
    correo: str = "nadie@example.invalid",
    contrasena: str = "da-igual",
    ruta: str = ACCESO,
    **cabeceras: str,
) -> int:
    evento = evento_con_json(
        metodo="POST",
        ruta=ruta,
        datos={"email": correo, "password": contrasena},
        cabeceras=cabeceras,
        direccion_de_origen=origen,
    )
    return int(invocar(handler, evento)["statusCode"])


def _contadores(sesion: Session) -> set[str]:
    return set(sesion.execute(select(LoginRateLimit.client_key)).scalars())


# --- a y b: la configuracion de produccion ----------------------------------
def test_con_cero_saltos_falsificar_cabeceras_no_evade_el_limite(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    handler = handler_con_saltos(0)

    estados = [
        _intentar(
            handler,
            CLIENTE,
            **{
                "x-forwarded-for": f"198.51.100.{n}",
                "forwarded": f"for=198.51.100.{n}",
                "x-real-ip": f"198.51.100.{n}",
                "cf-connecting-ip": f"198.51.100.{n}",
            },
        )
        for n in range(1, LIMITE + 2)
    ]

    assert estados == [401] * LIMITE + [429]
    assert _contadores(sesion_de_pruebas) == {CLIENTE}
    origenes = set(sesion_de_pruebas.execute(select(AuditEvent.ip_address)).scalars())
    assert origenes == {CLIENTE}


def test_con_cero_saltos_dos_clientes_no_comparten_limite(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    administrador(sesion_de_pruebas)
    handler = handler_con_saltos(0)
    for _ in range(LIMITE + 1):
        _intentar(handler, CLIENTE)

    assert _intentar(handler, CLIENTE) == 429
    assert _intentar(handler, PROPIETARIO, CORREO, CONTRASENA) == 200
    assert _contadores(sesion_de_pruebas) == {CLIENTE, PROPIETARIO}


# --- c y d: un salto --------------------------------------------------------
def test_control_con_un_salto_una_cabecera_sin_reescribir_evade_el_limite(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    handler = handler_con_saltos(1)

    estados = [
        _intentar(handler, CLIENTE, **{"x-forwarded-for": f"198.51.100.{n}"})
        for n in range(1, LIMITE + 2)
    ]

    assert 429 not in estados
    assert len(_contadores(sesion_de_pruebas)) == LIMITE + 1


def test_con_un_salto_vale_la_direccion_que_anade_el_gateway(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    handler = handler_con_saltos(1)

    estados = [
        _intentar(handler, CLIENTE, **{"x-forwarded-for": f"198.51.100.{n}, {CLIENTE}"})
        for n in range(1, LIMITE + 2)
    ]

    assert estados[-1] == 429
    assert _contadores(sesion_de_pruebas) == {CLIENTE}


# --- e, f y g: un CDN delante, que se decide en Task/035 --------------------
def test_control_un_cdn_con_cero_saltos_mezcla_a_todos_los_visitantes(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    administrador(sesion_de_pruebas)
    handler = handler_con_saltos(0)
    for _ in range(LIMITE + 1):
        _intentar(handler, CDN, **{"x-forwarded-for": f"{CLIENTE}, {CDN}"})

    propietario = _intentar(
        handler, CDN, CORREO, CONTRASENA, **{"x-forwarded-for": f"{PROPIETARIO}, {CDN}"}
    )

    assert propietario == 429, "otro visitante agoto el limite del propietario"
    assert _contadores(sesion_de_pruebas) == {CDN}


def test_un_cdn_delante_exige_dos_saltos(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    administrador(sesion_de_pruebas)
    handler = handler_con_saltos(2)

    estados = [
        _intentar(handler, CDN, **{"x-forwarded-for": f"198.51.100.{n}, {CLIENTE}, {CDN}"})
        for n in range(1, LIMITE + 2)
    ]
    propietario = _intentar(
        handler, CDN, CORREO, CONTRASENA, **{"x-forwarded-for": f"{PROPIETARIO}, {CDN}"}
    )

    assert estados[-1] == 429
    assert propietario == 200
    assert _contadores(sesion_de_pruebas) == {CLIENTE, PROPIETARIO}


def test_control_con_dos_saltos_quien_esquiva_el_cdn_elige_su_direccion(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    handler = handler_con_saltos(2)

    estados = [
        _intentar(handler, CLIENTE, **{"x-forwarded-for": f"198.51.100.{n}, {CLIENTE}"})
        for n in range(1, LIMITE + 2)
    ]

    assert 429 not in estados
    assert CLIENTE not in _contadores(sesion_de_pruebas)


# --- Login codificado (precision B del usuario) -----------------------------
#: Escrituras del login que API Gateway podria enviar por `ANY /api/v1/{proxy+}`,
#: la ruta general, en lugar de por la del login, que tiene un limite propio.
LOGIN_CODIFICADO = (
    "/api/v1/admin/auth/%6Cogin",
    "/api/v1/admin/auth/%6cogin",
    "/api/v1/admin/auth/l%6Fgin",
    "/api/v1/admin/auth/%6C%6F%67%69%6E",
    "/api/v1/admin/%61uth/login",
    "/api/v1/%61dmin/auth/login",
    "/api/v1/admin%2Fauth%2Flogin",
    "/api/v1/admin/auth%2flogin",
)


def test_un_login_codificado_comparte_el_limite_con_el_literal(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session
) -> None:
    """Cambiar la escritura en cada intento no da mas intentos: siguen siendo diez."""
    administrador(sesion_de_pruebas)
    handler = handler_con_saltos(0)
    variantes = (ACCESO, *LOGIN_CODIFICADO, ACCESO)
    assert len(variantes) == LIMITE

    estados = [_intentar(handler, CLIENTE, ruta=ruta) for ruta in variantes]

    assert estados == [401] * LIMITE
    assert _contadores(sesion_de_pruebas) == {CLIENTE}
    for ruta in variantes:
        # Tampoco con las credenciales correctas: el limite corta antes de comprobarlas.
        assert _intentar(handler, CLIENTE, CORREO, CONTRASENA, ruta=ruta) == 429, ruta


@pytest.mark.parametrize(
    "ruta",
    [
        "/api/v1/admin/auth/%256Cogin",
        "/api/v1/admin/auth/login%00",
        "/api/v1/admin/auth/./login",
        "/api/v1/admin/auth//login",
        "/api/v1/admin/auth/LOGIN",
        "/API/v1/admin/auth/login",
    ],
)
def test_una_escritura_que_no_es_el_login_no_autentica(
    handler_con_saltos: FabricaDeHandler, sesion_de_pruebas: Session, ruta: str
) -> None:
    """Con las credenciales correctas, para que solo la ruta explique el rechazo."""
    administrador(sesion_de_pruebas)

    assert _intentar(handler_con_saltos(0), CLIENTE, CORREO, CONTRASENA, ruta=ruta) == 404
    assert _contadores(sesion_de_pruebas) == set()
