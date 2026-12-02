"""Contrato D-23: CA regional fijada en el artefacto, nunca confianza implícita."""

from __future__ import annotations

import json
import ssl
from pathlib import Path

import pytest

from scripts import empaquetar_lambda as emp

CA = "app/certificates/rds-us-east-2-bundle.pem"
RAIZ = Path(__file__).resolve().parents[2]


def _arbol(raiz: Path, certificado: bytes | None) -> Path:
    for nombre in ("app/__init__.py", "app/main.py", "app/lambda_handler.py"):
        destino = raiz / nombre
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text("", encoding="utf-8")
    if certificado is not None:
        destino = raiz / CA
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_bytes(certificado)
    return raiz


def _paquete(raiz: Path, salida: Path, certificado: bytes | None) -> None:
    _arbol(raiz, certificado)
    lock = (RAIZ / "requirements.lock").read_text(encoding="utf-8")
    distribuciones = emp.distribuciones_del_lock(lock)
    for nombre, version in distribuciones.items():
        metadata = raiz / f"{nombre}-{version}.dist-info/METADATA"
        metadata.parent.mkdir(parents=True)
        metadata.write_text("", encoding="utf-8")
    entradas = emp.recolectar_entradas(raiz)
    salida.mkdir()
    zip_ = salida / emp.NOMBRE_DEL_ARTEFACTO
    emp.escribir_zip(entradas, zip_)
    manifiesto = emp.construir_manifiesto(
        entradas=entradas,
        artefacto=zip_,
        medida=emp.medir(entradas, zip_),
        distribuciones=distribuciones,
        lock=lock,
        entorno={},
    )
    (salida / emp.NOMBRE_DEL_MANIFIESTO).write_text(json.dumps(manifiesto), encoding="utf-8")
    (salida / f"{emp.NOMBRE_DEL_ARTEFACTO}.sha256").write_text(
        f"{emp.sha256_de(zip_)}  {zip_.name}\n", encoding="utf-8"
    )


def test_ca_publica_fijada_contiene_solo_tres_raices_regionales() -> None:
    contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    contexto.load_verify_locations(cafile=str(RAIZ / CA))
    certificados = contexto.get_ca_certs()
    assert len(certificados) == 3
    for certificado in certificados:
        assert certificado["subject"] == certificado["issuer"]
        assert "us-east-2" in str(certificado["subject"])
    assert b"PRIVATE KEY" not in (RAIZ / CA).read_bytes()


def test_el_layout_exige_ca_aunque_el_handler_exista(tmp_path: Path) -> None:
    entradas = emp.recolectar_entradas(_arbol(tmp_path, None))
    with pytest.raises(emp.ErrorDeEmpaquetado, match="rds-us-east-2-bundle"):
        emp.verificar_layout([entrada.ruta for entrada in entradas])


def test_la_ruta_exacta_de_ca_publica_se_admite() -> None:
    emp.verificar_contenido([CA])


@pytest.mark.parametrize("ruta", ["app/certificates/otra.pem", "rds-us-east-2-bundle.pem"])
def test_otros_pem_siguen_prohibidos(ruta: str) -> None:
    with pytest.raises(emp.ErrorDeEmpaquetado, match="pem"):
        emp.verificar_contenido([ruta])


@pytest.mark.parametrize(
    "contenido",
    [b"CA de otra region", b"-----BEGIN PRIVATE KEY-----\nficticia\n", b""],
)
def test_construccion_rechaza_bytes_no_fijados(tmp_path: Path, contenido: bytes) -> None:
    _arbol(tmp_path, contenido)
    with pytest.raises(emp.ErrorDeEmpaquetado, match="CA_RDS_INTEGRIDAD"):
        emp.verificar_ca_rds((tmp_path / CA).read_bytes())


def test_construccion_acepta_la_ca_fijada(tmp_path: Path) -> None:
    _arbol(tmp_path, (RAIZ / CA).read_bytes())
    emp.verificar_ca_rds((tmp_path / CA).read_bytes())


@pytest.mark.parametrize("contenido", [None, b"CA sustituida"])
def test_zip_rechazado_aun_con_checksum_y_manifiesto_recalculados(
    tmp_path: Path, contenido: bytes | None
) -> None:
    salida = tmp_path / "salida"
    _paquete(tmp_path / "arbol", salida, contenido)
    motivo = "rds-us-east-2-bundle" if contenido is None else "CA_RDS_INTEGRIDAD"
    with pytest.raises(emp.ErrorDeEmpaquetado, match=motivo):
        emp.verificar(salida)


def test_zip_valido_se_verifica_sin_consultar_la_ca_del_arbol_fuente(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    salida = tmp_path / "salida"
    _paquete(tmp_path / "arbol", salida, (RAIZ / CA).read_bytes())
    fuente = tmp_path / "fuente_sin_ca"
    fuente.mkdir()
    (fuente / "requirements.lock").write_bytes((RAIZ / "requirements.lock").read_bytes())
    monkeypatch.setattr(emp, "raiz_del_repositorio", lambda: fuente)
    assert emp.verificar(salida) == 0
