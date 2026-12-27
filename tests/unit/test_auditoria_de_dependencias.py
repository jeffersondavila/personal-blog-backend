"""Control S-09 del backend: `scripts/auditar_dependencias.py`.

Matriz de comportamiento. "Exacta" significa el mismo CVE, paquete, version instalada, version
corregida, severidad y artefacto.

| Caso | Resultado |
| --- | --- |
| Sin hallazgos y sin aceptaciones para el artefacto | verde |
| Hallazgo con aceptacion exacta y vigente, ultimo dia incluido | verde, y visible en la salida |
| Fecha de revision superada | verde con aviso |
| Aceptacion vencida | rojo |
| Otro hallazgo, o uno aceptado con cualquier campo distinto | rojo |
| Hallazgo aceptado que ya no aparece | rojo: la aceptacion se retira |
| Informe que no cubre el lock o que contradice el codigo de salida | rojo |

Las pruebas usan una aceptacion sintetica: solo `test_la_unica_aceptacion_real` habla de la de
verdad y se retira con ella.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from scripts import auditar_dependencias
from scripts.auditar_dependencias import ACEPTACIONES, AceptacionTemporal, main

ACEPTADA = AceptacionTemporal(
    id="CVE-2099-0001",
    package="paquete-a",
    severity="MEDIUM",
    installed_version="1.0.0",
    fixed_version="",
    artifacts=("requirements.lock", "imagen"),
    review_on=date(2099, 1, 2),
    expires_after=date(2099, 1, 9),
    reason="motivo sintetico",
)
VIGENTE = date(2099, 1, 1)
LOCK = "".join(
    f"{nombre}=={version} \\\n    --hash=sha256:{'0' * 64}\n"
    for nombre, version in (("paquete-a", "1.0.0"), ("paquete-b", "2.0.0"))
)

type Informe = dict[str, Any]
type Ejecutar = Callable[..., int]


def de_pip_audit(*vulnerabilidades: Informe, en: str = "paquete-a") -> Informe:
    """Informe de `pip-audit --format json` que cubre `LOCK`."""
    return {
        "dependencies": [
            {
                "name": nombre,
                "version": version,
                "vulns": list(vulnerabilidades) if nombre == en else [],
            }
            for nombre, version in (("paquete-a", "1.0.0"), ("paquete-b", "2.0.0"))
        ],
        "fixes": [],
    }


def vulnerabilidad(**cambios: object) -> Informe:
    return {
        "id": "CVE-2099-0001",
        "fix_versions": [],
        "aliases": ["GHSA-aaaa-bbbb-cccc"],
        "description": "sintetica",
        **cambios,
    }


def de_trivy(**cambios: object) -> Informe:
    """Informe de `trivy image --format json` con la vulnerabilidad aceptada y otra ajena."""
    aceptada = {
        "VulnerabilityID": "CVE-2099-0001",
        "PkgName": "paquete-a",
        "InstalledVersion": "1.0.0",
        "Severity": "MEDIUM",
        **cambios,
    }
    ajena = {
        "VulnerabilityID": "CVE-2099-7777",
        "PkgName": "libc6",
        "InstalledVersion": "2.41",
        "Severity": "HIGH",
    }
    return {
        "Results": [
            {"Target": "debian", "Vulnerabilities": [ajena]},
            {"Target": "Python", "Vulnerabilities": [aceptada]},
            {"Target": "sin hallazgos"},
        ]
    }


@pytest.fixture
def auditar(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ejecutar:
    """Ejecuta el control sobre un lock, con la fecha y las aceptaciones fijadas."""

    def ejecutar(
        informe: Informe,
        *,
        codigo: int = 1,
        hoy: date = VIGENTE,
        lock: str = LOCK,
        nombre: str = "requirements.lock",
        aceptaciones: tuple[AceptacionTemporal, ...] = (ACEPTADA,),
    ) -> int:
        monkeypatch.setattr(auditar_dependencias, "ACEPTACIONES", aceptaciones)
        (tmp_path / nombre).write_text(lock, encoding="utf-8")
        (tmp_path / "informe.json").write_text(json.dumps(informe), encoding="utf-8")
        argumentos = [
            "lock",
            str(tmp_path / nombre),
            str(tmp_path / "informe.json"),
            str(codigo),
        ]
        return main(argumentos, hoy=hoy)

    return ejecutar


@pytest.fixture
def revisar_imagen(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Ejecutar:
    """Ejecuta el control sobre la imagen, con la fecha y las aceptaciones fijadas."""

    def ejecutar(informe: Informe, *, hoy: date = VIGENTE) -> int:
        monkeypatch.setattr(auditar_dependencias, "ACEPTACIONES", (ACEPTADA,))
        (tmp_path / "imagen.json").write_text(json.dumps(informe), encoding="utf-8")
        return main(["imagen", str(tmp_path / "imagen.json")], hoy=hoy)

    return ejecutar


def test_sin_hallazgos_ni_aceptaciones_es_verde(auditar: Ejecutar) -> None:
    assert auditar(de_pip_audit(), codigo=0, aceptaciones=()) == 0


def test_la_aceptacion_exacta_es_verde_y_deja_el_hallazgo_a_la_vista(
    auditar: Ejecutar, capsys: pytest.CaptureFixture[str]
) -> None:
    assert auditar(de_pip_audit(vulnerabilidad())) == 0
    salida = capsys.readouterr().out
    for texto in ("CVE-2099-0001", "paquete-a", "1.0.0", "2099-01-02", "2099-01-09", "motivo"):
        assert texto in salida


@pytest.mark.parametrize(
    ("hoy", "codigo", "aviso"),
    [
        (date(2099, 1, 2), 0, False),
        (date(2099, 1, 3), 0, True),
        (date(2099, 1, 9), 0, True),
        (date(2099, 1, 10), 1, False),
    ],
)
def test_la_revision_avisa_y_el_vencimiento_bloquea_desde_el_dia_siguiente(
    auditar: Ejecutar,
    revisar_imagen: Ejecutar,
    capsys: pytest.CaptureFixture[str],
    hoy: date,
    codigo: int,
    aviso: bool,
) -> None:
    for revisar, informe in (
        (auditar, de_pip_audit(vulnerabilidad())),
        (revisar_imagen, de_trivy()),
    ):
        assert revisar(informe, hoy=hoy) == codigo
        salida = capsys.readouterr().out
        assert ("AVISO" in salida) is aviso
        assert ("VENCIO" in salida) is (codigo == 1)


@pytest.mark.parametrize(
    "informe",
    [
        pytest.param(de_pip_audit(vulnerabilidad(id="CVE-2099-0002")), id="otro-cve"),
        pytest.param(de_pip_audit(vulnerabilidad(fix_versions=["1.0.1"])), id="ya-hay-correccion"),
        pytest.param(de_pip_audit(vulnerabilidad(), en="paquete-b"), id="otro-paquete"),
        pytest.param(
            de_pip_audit(vulnerabilidad(), vulnerabilidad(id="CVE-2099-0002")), id="uno-mas"
        ),
        pytest.param(
            de_pip_audit(vulnerabilidad(id="PYSEC-1", aliases=["CVE-2099-0001", "CVE-2099-0002"])),
            id="dos-cve-en-uno",
        ),
    ],
)
def test_un_hallazgo_sin_aceptacion_exacta_es_rojo(
    auditar: Ejecutar, capsys: pytest.CaptureFixture[str], informe: Informe
) -> None:
    assert auditar(informe) == 1
    assert "sin aceptacion exacta" in capsys.readouterr().out


def test_otra_version_instalada_es_roja(
    auditar: Ejecutar, capsys: pytest.CaptureFixture[str]
) -> None:
    informe = de_pip_audit(vulnerabilidad())
    informe["dependencies"][0]["version"] = "1.0.1"
    assert auditar(informe, lock=LOCK.replace("paquete-a==1.0.0", "paquete-a==1.0.1")) == 1
    assert "sin aceptacion exacta" in capsys.readouterr().out


def test_otro_lock_no_hereda_la_aceptacion(
    auditar: Ejecutar, capsys: pytest.CaptureFixture[str]
) -> None:
    assert auditar(de_pip_audit(vulnerabilidad()), nombre="requirements-dev.lock") == 1
    assert "sin aceptacion exacta" in capsys.readouterr().out


def test_el_mismo_cve_se_reconoce_aunque_pip_audit_anteponga_su_pysec(auditar: Ejecutar) -> None:
    """`pip-audit` pone el identificador PYSEC por delante del CVE en cuanto PyPI lo asigna."""
    alias = ["GHSA-aaaa-bbbb-cccc", "CVE-2099-0001"]
    assert auditar(de_pip_audit(vulnerabilidad(id="PYSEC-2099-1", aliases=alias))) == 0


def test_una_aceptacion_que_sobra_es_roja(
    auditar: Ejecutar, revisar_imagen: Ejecutar, capsys: pytest.CaptureFixture[str]
) -> None:
    """Al corregir el paquete, la aceptacion se retira en el mismo cambio y no se queda abierta."""
    assert auditar(de_pip_audit(), codigo=0) == 1
    assert "retira su aceptacion" in capsys.readouterr().out
    assert revisar_imagen({"Results": []}) == 1
    assert "retira su aceptacion" in capsys.readouterr().out


@pytest.mark.parametrize(
    "dependencias",
    [
        pytest.param([], id="vacio"),
        pytest.param([("paquete-a", "1.0.0")], id="falta-una"),
        pytest.param([("paquete-a", "1.0.0"), ("paquete-b", "2.0.1")], id="otra-version"),
        pytest.param(
            [("paquete-a", "1.0.0"), ("paquete-b", "2.0.0"), ("paquete-c", "3.0.0")], id="sobra-una"
        ),
    ],
)
def test_un_informe_que_no_cubre_el_lock_es_rojo(
    auditar: Ejecutar, capsys: pytest.CaptureFixture[str], dependencias: list[tuple[str, str]]
) -> None:
    informe = {"dependencies": [{"name": n, "version": v, "vulns": []} for n, v in dependencias]}
    assert auditar(informe, codigo=0, aceptaciones=()) == 1
    assert "no cubre exactamente" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("informe", "codigo"),
    [
        pytest.param(de_pip_audit(vulnerabilidad()), 0, id="con-hallazgos-y-exito"),
        pytest.param(de_pip_audit(vulnerabilidad()), 2, id="error-de-la-herramienta"),
        pytest.param(de_pip_audit(), 1, id="sin-hallazgos-y-fallo"),
    ],
)
def test_un_codigo_de_salida_que_contradice_el_informe_es_rojo(
    auditar: Ejecutar, capsys: pytest.CaptureFixture[str], informe: Informe, codigo: int
) -> None:
    assert auditar(informe, codigo=codigo) == 1
    assert "codigo de salida" in capsys.readouterr().out


def test_la_imagen_acepta_solo_la_identidad_completa(revisar_imagen: Ejecutar) -> None:
    """Los hallazgos ajenos no se juzgan aqui: los juzga el paso bloqueante de Trivy."""
    assert revisar_imagen(de_trivy()) == 0


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("Severity", "HIGH"),
        ("FixedVersion", "1.0.1"),
        ("InstalledVersion", "1.0.1"),
        ("PkgName", "paquete-b"),
    ],
)
def test_en_la_imagen_cualquier_campo_distinto_es_rojo(
    revisar_imagen: Ejecutar, capsys: pytest.CaptureFixture[str], campo: str, valor: str
) -> None:
    """`pip-audit` no publica la severidad: es Trivy quien permite comprobarla."""
    assert revisar_imagen(de_trivy(**{campo: valor})) == 1
    assert "sin aceptacion exacta" in capsys.readouterr().out


def test_la_unica_aceptacion_real() -> None:
    """Autorizada por el usuario el 2026-12-27. Se retira al adoptar un Pillow corregido."""
    (aceptada,) = ACEPTACIONES
    assert (aceptada.id, aceptada.package, aceptada.severity) == (
        "CVE-2026-137940",
        "pillow",
        "MEDIUM",
    )
    assert (aceptada.installed_version, aceptada.fixed_version) == ("13.0.0", "")
    assert aceptada.artifacts == ("requirements.lock", "requirements-dev.lock", "imagen")
    assert (aceptada.review_on, aceptada.expires_after) == (date(2027, 1, 2), date(2027, 1, 9))
