"""Control S-09 de las dependencias de Python, con aceptaciones temporales exactas.

`pip-audit` solo sabe ignorar por identificador (`--ignore-vuln`): oculta el hallazgo, no mira la
version y no caduca. Este control lee su informe JSON y exige que cada hallazgo coincida, campo por
campo, con una aceptacion vigente. Todo lo demas falla, incluida una aceptacion que ya no
corresponde a ningun hallazgo.

`pip-audit` no publica la severidad; Trivy si. Por eso la aceptacion se comprueba tambien en la
imagen, donde los demas hallazgos los sigue juzgando el paso bloqueante de Trivy.

    python -m scripts.auditar_dependencias lock <lock> <informe de pip-audit> <su codigo de salida>
    python -m scripts.auditar_dependencias imagen <informe de Trivy>

Aceptar no es corregir: el hallazgo sigue presente y se imprime en cada ejecucion.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from scripts.empaquetar_lambda import distribuciones_del_lock, normalizar_nombre

type Hallazgo = dict[str, str]


@dataclass(frozen=True)
class AceptacionTemporal:
    """Hallazgo sin corregir que se acepta hasta el final (UTC) del dia `expires_after`."""

    id: str
    package: str
    severity: str
    installed_version: str
    fixed_version: str
    artifacts: tuple[str, ...]
    review_on: date
    expires_after: date
    reason: str


ACEPTACIONES: tuple[AceptacionTemporal, ...] = (
    AceptacionTemporal(
        id="CVE-2026-137940",
        package="pillow",
        severity="MEDIUM",
        installed_version="13.0.0",
        fixed_version="",
        artifacts=("requirements.lock", "requirements-dev.lock", "imagen"),
        review_on=date(2027, 1, 2),
        expires_after=date(2027, 1, 9),
        reason=(
            "ImageMath puede terminar el proceso al dividir INT32_MIN entre -1; la aplicacion no "
            "usa ImageMath. Aceptada por el propietario el 2026-12-27 para recuperar la CI. "
            "Correccion esperada: Pillow 13.1.0, prevista para el 2027-01-02."
        ),
    ),
)


def identificador(vulnerabilidad: dict[str, Any]) -> str:
    """El CVE, aunque `pip-audit` anteponga su PYSEC o su GHSA."""
    todos = {vulnerabilidad["id"], *vulnerabilidad["aliases"]}
    cves = sorted(uno for uno in todos if uno.startswith("CVE-"))
    return "+".join(cves) or str(vulnerabilidad["id"])


def hallazgos_de_pip_audit(informe: dict[str, Any]) -> list[Hallazgo]:
    return [
        {
            "id": identificador(vulnerabilidad),
            "package": normalizar_nombre(dependencia["name"]),
            "installed_version": dependencia["version"],
            "fixed_version": ", ".join(vulnerabilidad["fix_versions"]),
        }
        for dependencia in informe["dependencies"]
        for vulnerabilidad in dependencia["vulns"]
    ]


def hallazgos_de_trivy(informe: dict[str, Any]) -> list[Hallazgo]:
    """Solo los CVE con aceptacion: los demas los juzga el paso bloqueante de la imagen."""
    aceptados = {aceptacion.id for aceptacion in ACEPTACIONES}
    return [
        {
            "id": vulnerabilidad["VulnerabilityID"],
            "package": normalizar_nombre(vulnerabilidad["PkgName"]),
            "severity": vulnerabilidad["Severity"],
            "installed_version": vulnerabilidad["InstalledVersion"],
            "fixed_version": vulnerabilidad.get("FixedVersion", ""),
        }
        for resultado in informe["Results"]
        for vulnerabilidad in resultado.get("Vulnerabilities") or []
        if vulnerabilidad["VulnerabilityID"] in aceptados
    ]


def juzgar(hallazgos: Sequence[Hallazgo], artefacto: str, hoy: date) -> list[str]:
    """Imprime cada hallazgo aceptado y devuelve los motivos de fallo."""
    fallos: list[str] = []
    pendientes = [una for una in ACEPTACIONES if artefacto in una.artifacts]
    usadas: set[AceptacionTemporal] = set()
    for hallazgo in hallazgos:
        aceptacion = next(
            (
                una
                for una in pendientes
                if all(getattr(una, campo) == valor for campo, valor in hallazgo.items())
            ),
            None,
        )
        if aceptacion is None:
            fallos.append(f"hallazgo sin aceptacion exacta: {hallazgo}")
            continue
        usadas.add(aceptacion)
        print(
            f"ACEPTADO TEMPORALMENTE, NO CORREGIDO: {aceptacion.id} {aceptacion.package} "
            f"{aceptacion.installed_version} ({aceptacion.severity}; version corregida: "
            f"{aceptacion.fixed_version or 'ninguna publicada'}). Revision {aceptacion.review_on}; "
            f"vence despues del {aceptacion.expires_after} (UTC). {aceptacion.reason}"
        )
        if hoy > aceptacion.expires_after:
            fallos.append(f"VENCIO la aceptacion de {aceptacion.id}: {aceptacion.expires_after}")
        elif hoy > aceptacion.review_on:
            print(f"AVISO: la revision de {aceptacion.id} esta pendiente desde su fecha.")
    fallos += [
        f"{una.id} ya no aparece como se acepto: retira su aceptacion"
        for una in pendientes
        if una not in usadas
    ]
    return fallos


def main(argumentos: Sequence[str], *, hoy: date | None = None) -> int:
    hoy = hoy or datetime.now(UTC).date()
    match argumentos:
        case ["lock", lock, ruta, codigo]:
            artefacto = Path(lock).name
            informe = json.loads(Path(ruta).read_text(encoding="utf-8"))
            hallazgos = hallazgos_de_pip_audit(informe)
            fallos = juzgar(hallazgos, artefacto, hoy)
            auditadas = {
                normalizar_nombre(una["name"]): una["version"] for una in informe["dependencies"]
            }
            if auditadas != distribuciones_del_lock(Path(lock).read_text(encoding="utf-8")):
                fallos.append("el informe no cubre exactamente las distribuciones del lock")
            if codigo != str(int(bool(hallazgos))):
                fallos.append(f"el codigo de salida {codigo} de pip-audit contradice su informe")
        case ["imagen", ruta]:
            artefacto = "imagen"
            informe = json.loads(Path(ruta).read_text(encoding="utf-8"))
            hallazgos = hallazgos_de_trivy(informe)
            fallos = juzgar(hallazgos, artefacto, hoy)
        case _:
            print(__doc__)
            return 2
    for fallo in fallos:
        print(f"FALLO: {fallo}")
    print(
        f"S-09 {artefacto} ({hoy} UTC): {len(hallazgos)} hallazgo(s) revisado(s), "
        f"{len(fallos)} fallo(s)."
    )
    return int(bool(fallos))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
