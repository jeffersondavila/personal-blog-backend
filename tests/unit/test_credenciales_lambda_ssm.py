"""Contrato DH-032-2 sin credenciales AWS ni conexiones externas."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from botocore.exceptions import ClientError
from sqlalchemy.exc import InvalidatePoolError

from app.shared.configuration import Settings
from app.shared.database.credenciales import ErrorCredencialesSql, LectorSSM, configurar_motor

ARN = "arn:aws:ssm:us-east-2:111122223333:parameter/blog-prod/datos/blog_app"
URL = "postgresql://blog_app@blog-prod-postgres.abcdefghijkl.us-east-2.rds.amazonaws.com:5432/blog"
CANARIO = "fixture-only@:/#%+"
SEGUNDO = "fixture-rotated!?@"


@pytest.fixture(autouse=True)
def bloquear_transporte_sdk() -> Iterator[None]:
    with patch(
        "botocore.httpsession.URLLib3Session.send", side_effect=AssertionError("SDK sin red")
    ):
        yield


def _respuesta(version: int = 1, valor: str = CANARIO, **cambios: object) -> dict[str, object]:
    return {
        "Parameter": {
            "ARN": ARN,
            "Name": "/blog-prod/datos/blog_app",
            "Type": "SecureString",
            "Version": version,
            "Value": valor,
            **cambios,
        }
    }


def _settings(**overrides: object) -> Settings:
    return Settings(
        **{
            "database_url": URL,
            "database_parameter_arn": ARN,
            "storage_provider": "s3",
            "storage_bucket": "blog-test",
            "public_site_base_url": "http://localhost:8081",
            **overrides,
        }
    )


def test_lee_parametro_exacto_y_renueva_solo_al_vencer() -> None:
    reloj = Mock(return_value=1.0)
    cliente = Mock()
    cliente.get_parameter.side_effect = [_respuesta(), _respuesta(2, SEGUNDO)]
    lector = LectorSSM(ARN, cliente, reloj=reloj)
    primera = lector.obtener()
    assert lector.obtener() is primera
    assert CANARIO not in repr(primera)
    cliente.get_parameter.assert_called_once_with(Name=ARN, WithDecryption=True)
    reloj.return_value += 60
    nueva = lector.obtener()
    assert nueva.version == 2 and nueva.password == SEGUNDO


@pytest.mark.parametrize(
    "cambios",
    [
        {"Type": "String"},
        {"ARN": ARN.replace("blog_app", "blog_migrate")},
        {"Value": ""},
        {"Value": "x\x00y"},
        {"Version": True},
    ],
)
def test_respuesta_invalida_falla_cerrada(cambios: dict[str, object]) -> None:
    cliente = Mock()
    cliente.get_parameter.return_value = _respuesta(**cambios)
    with pytest.raises(ErrorCredencialesSql):
        LectorSSM(ARN, cliente).obtener()


def test_fallo_de_renovacion_no_devuelve_password_viejo() -> None:
    reloj = Mock(return_value=0.0)
    cliente = Mock()
    cliente.get_parameter.side_effect = [
        _respuesta(),
        ClientError(
            {"Error": {"Code": "AccessDeniedException", "Message": CANARIO}}, "GetParameter"
        ),
        _respuesta(2, SEGUNDO),
    ]
    lector = LectorSSM(ARN, cliente, reloj=reloj)
    lector.obtener()
    reloj.return_value = 60
    with pytest.raises(ErrorCredencialesSql) as exc:
        lector.obtener()
    assert CANARIO not in str(exc.value) and exc.value.__suppress_context__
    assert lector.obtener().version == 2


@pytest.mark.parametrize(
    "url",
    [
        URL.replace("blog_app@", "blog_migrate@"),
        URL.replace("blog_app@", "blog_app:fixture@"),
        URL + "?sslmode=disable",
        URL.replace("us-east-2.rds.amazonaws.com", "example.net"),
    ],
)
def test_configuracion_ssm_rechaza_url_fuera_del_contrato(url: str) -> None:
    with pytest.raises(ValueError, match="blog_app"):
        _settings(database_url=url)


def test_inyecta_password_sin_mutar_parametros_y_recicla_por_version() -> None:
    reloj = Mock(return_value=2.0)
    cliente = Mock()
    cliente.get_parameter.side_effect = [_respuesta(), _respuesta(2, SEGUNDO)]
    lector = LectorSSM(ARN, cliente, reloj=reloj)
    with (
        patch("app.shared.database.credenciales.lector_del_parametro", return_value=lector),
        patch("app.shared.database.credenciales.event.listen") as escuchar,
    ):
        engine = Mock()
        assert configurar_motor(engine, _settings()) is engine
        callbacks = {call.args[1]: call.args[2] for call in escuchar.call_args_list}
        dialecto, registro = Mock(), Mock(info={})
        base = {"host": "base-sintetica"}
        callbacks["do_connect"](dialecto, registro, [], base)
        assert base == {"host": "base-sintetica"}
        llamada = dialecto.connect.call_args.kwargs
        assert llamada["password"] == CANARIO and llamada["sslmode"] == "verify-full"
        assert Path(llamada["sslrootcert"]).name == "rds-us-east-2-bundle.pem"
        callbacks["checkout"](None, registro, None)
        reloj.return_value += 60
        with pytest.raises(InvalidatePoolError):
            callbacks["checkout"](None, registro, None)
        callbacks["do_connect"](dialecto, registro, [], base)
        assert dialecto.connect.call_args.kwargs["password"] == SEGUNDO
