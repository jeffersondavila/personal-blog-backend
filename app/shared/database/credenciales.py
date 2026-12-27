"""Custodia en memoria de la credencial SQL del runtime de Lambda."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Any, Protocol, cast

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import Engine, event
from sqlalchemy.engine.interfaces import DBAPIConnection, Dialect
from sqlalchemy.exc import InvalidatePoolError, SQLAlchemyError
from sqlalchemy.pool import ConnectionPoolEntry

from app.shared.configuration import Settings

_TTL_S = 60
_CA = Path(__file__).resolve().parents[2] / "certificates/rds-us-east-2-bundle.pem"
_CA_SHA256 = "d46e1bdfda05c8e7644e50930806a19b139a222542bf0348082fb59ece2b5fa5"


class ErrorCredencialesSql(SQLAlchemyError):  # noqa: N818
    """Fallo de custodia sin datos del proveedor ni de la conexión."""


class _ClienteSSM(Protocol):
    def get_parameter(self, **kwargs: str | bool) -> Mapping[str, Any]: ...


@dataclass(frozen=True, slots=True)
class Credencial:
    version: int
    password: str = field(repr=False)


class LectorSSM:
    """Una entrada por entorno de ejecución, sin fallback después del vencimiento."""

    def __init__(
        self, arn: str, cliente: _ClienteSSM, *, reloj: Callable[[], float] = monotonic
    ) -> None:
        self._arn = arn
        self._cliente = cliente
        self._reloj = reloj
        self._lock = Lock()
        self._vigente: Credencial | None = None
        self._vence = 0.0

    def obtener(self) -> Credencial:
        with self._lock:
            if self._vigente is not None and self._reloj() < self._vence:
                return self._vigente
            self._vigente = None
            try:
                respuesta = self._cliente.get_parameter(Name=self._arn, WithDecryption=True)
            except (BotoCoreError, ClientError):
                raise ErrorCredencialesSql("No se pudo leer la credencial SQL") from None
            parametro = respuesta.get("Parameter")
            if not isinstance(parametro, Mapping):
                raise ErrorCredencialesSql("Respuesta de credencial SQL inválida")
            password = parametro.get("Value")
            version = parametro.get("Version")
            if (
                parametro.get("ARN") != self._arn
                or parametro.get("Name") != self._arn.partition(":parameter")[2]
                or parametro.get("Type") != "SecureString"
                or type(version) is not int
                or version < 1
                or not isinstance(password, str)
                or not 1 <= len(password) <= 4096
                or "\0" in password
            ):
                raise ErrorCredencialesSql("Respuesta de credencial SQL inválida")
            credencial = Credencial(version, password)
            self._vigente = credencial
            self._vence = self._reloj() + _TTL_S
            return credencial


@lru_cache(maxsize=1)
def lector_del_parametro(arn: str) -> LectorSSM:
    region = arn.split(":")[3]
    cliente = boto3.Session().client(
        "ssm",
        region_name=region,
        endpoint_url=f"https://ssm.{region}.amazonaws.com",
        config=Config(
            connect_timeout=2,
            read_timeout=3,
            retries={"mode": "standard", "total_max_attempts": 2},
        ),
    )
    return LectorSSM(arn, cast(_ClienteSSM, cliente))


def configurar_motor(motor: Engine, settings: Settings) -> Engine:
    """Usa el mismo mecanismo en el pool de la aplicación y la sonda NullPool."""
    arn = settings.database_parameter_arn
    if arn is None:
        return motor
    if not _CA.is_file() or hashlib.sha256(_CA.read_bytes()).hexdigest() != _CA_SHA256:
        raise ErrorCredencialesSql("CA regional de RDS ausente o no válida")

    def conectar(
        dialecto: Dialect,
        registro: ConnectionPoolEntry,
        args: Sequence[Any],
        opciones: dict[str, Any],
    ) -> DBAPIConnection:
        credencial = lector_del_parametro(arn).obtener()
        # SQLAlchemy reutiliza opciones entre conexiones. El valor queda en una
        # copia local que se pasa directamente al driver, fuera de la URL y del motor.
        segura = {
            **opciones,
            "password": credencial.password,
            "sslmode": "verify-full",
            "sslrootcert": str(_CA),
            "gssencmode": "disable",
        }
        conexion = dialecto.connect(*args, **segura)
        registro.info["version_ssm"] = credencial.version
        return conexion

    def revisar_version(
        _conexion: DBAPIConnection, registro: ConnectionPoolEntry, _proxy: object
    ) -> None:
        vigente = lector_del_parametro(arn).obtener()
        if registro.info["version_ssm"] != vigente.version:
            # SQLAlchemy invalida las conexiones anteriores del pool y abre una
            # con el valor nuevo antes de entregar una sesión a la aplicación.
            raise InvalidatePoolError("Se renovó la credencial de la base de datos")

    event.listen(motor, "do_connect", conectar)
    event.listen(motor, "checkout", revisar_version)
    return motor
