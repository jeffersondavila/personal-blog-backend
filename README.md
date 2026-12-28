# personal-blog-backend

API del blog personal. **FastAPI + PostgreSQL.**

> **Estado: backend funcional del MVP.**
> `Task/005` establece la base técnica —configuración, log, errores, acceso a datos,
> migraciones, pruebas y `Dockerfile`—; `Task/008` el modelo de datos; `Task/009` la API
> pública; `Task/010` el almacenamiento de objetos; `Task/011` la autenticación
> administrativa; y `Task/012` la **API administrativa**.
>
> *Encabezado corregido en `Task/012`: seguía describiendo el estado de `Task/005`, que
> dejó de ser cierto con `Task/008`.*

---

## 1. Responsabilidad del repositorio

- API pública del blog (contenido publicado, paginación, filtros, búsqueda).
- API administrativa (CRUD, borradores, publicación, archivado).
- Modelo de dominio y persistencia en PostgreSQL.
- Migraciones de base de datos (Alembic).
- Autenticación administrativa y auditoría.
- Interfaz `ObjectStorage` para imágenes y archivos (MinIO en local, Amazon S3 en la nube).
- `Dockerfile` del servicio backend.
- Pruebas del backend.

## 2. Qué NO pertenece a este repositorio

- Interfaz de usuario, componentes o estilos → `personal-blog-frontend`.
- Docker Compose del entorno, Terraform, runbooks → `personal-blog-infra`.
- Roadmap, estado del proyecto, ADR → `personal-blog-infra`.
- Secretos, credenciales o archivos `.env` reales.

## 3. Referencias del backend

El estado de las tareas, la etapa y el avance del proyecto se consultan en
[`STATUS.md`](../personal-blog-infra/docs/project-management/STATUS.md).

Las rutas se registran en [`app/main.py`](app/main.py); las revisiones de la
base de datos están en [`alembic/versions`](alembic/versions), y la versión de
Python y las dependencias se declaran en [`pyproject.toml`](pyproject.toml).

---

## 4. Requisitos

- **Python 3.12**.
- **Docker Desktop**, para el entorno local de `personal-blog-infra` (PostgreSQL, MinIO,
  Portainer) y para construir la imagen del backend.
- El entorno local **levantado**: ver
  [runbook de entorno local](../personal-blog-infra/docs/runbooks/local-environment.md).

## 5. Puesta en marcha

```powershell
# 1. Entorno virtual
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Dependencias de desarrollo (incluye las de ejecución)
# OJO: en Windows esta orden NO instala el árbol bloqueado. Ver 5.1.
pip install -e ".[dev]"

# 3. Configuración local
Copy-Item .env.example .env
# Edita .env y pon la contraseña real de PostgreSQL (la del .env de personal-blog-infra)

# 4. Migraciones
alembic upgrade head

# 5. Servidor de desarrollo
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Comprobación rápida:

```powershell
Invoke-WebRequest http://127.0.0.1:8000/health -UseBasicParsing | Select-Object -ExpandProperty Content
# {"status":"ok","service":"personal-blog-backend","version":"0.1.0"}
```

Documentación interactiva: <http://127.0.0.1:8000/docs>

> El puerto 8000 es una convención de desarrollo, no una decisión de infraestructura: si
> está ocupado, usa otro. El puerto definitivo del backend dentro del entorno local se fija
> en `Task/007`.

### 5.1 Dependencias: una fuente manual y dos *locks* generados

`pyproject.toml` es la **única** lista de dependencias que se edita a mano. De ella se
generan dos *locks* con las transitivas completas, un `--hash=sha256:` por distribución y
resolución fija para **Linux x86_64 + CPython 3.12**:

| Archivo | Contenido | Quién lo instala |
| --- | --- | --- |
| `requirements.lock` | Ejecución | El `Dockerfile`, con `--require-hashes` |
| `requirements-dev.lock` | Ejecución + desarrollo | La CI y el desarrollo sobre Linux, con `--require-hashes` |

`--require-hashes` es *fail-closed* dos veces: `pip` rechaza toda distribución cuyo digest
no coincida **y** exige que cada requisito que vaya a instalar venga fijado con `==` y con
hash.

**`--require-hashes` no desactiva la resolución de dependencias**, que es una opción
distinta (`--no-deps`). `pip` sigue recorriendo el árbol; lo que hace el modo es abortar en
cuanto encuentra una dependencia que no esté enumerada con versión exacta y hash. La
garantía viene, por tanto, del propio *lock*: enumera el cierre transitivo completo, así
que no queda nada que resolver libremente. Un *lock* incompleto no se instala en silencio,
falla.

Regenerar los *locks* tras tocar `pyproject.toml`:

```powershell
uv --version                    # debe ser la versión que fija el workflow
sh scripts/generar-locks.sh
```

El script es la única fuente de los argumentos de `uv pip compile`, incluida la fecha de
`--exclude-newer` que congela la foto del índice. Gracias a ella la resolución es
determinista y la CI puede regenerar y exigir `git diff --exit-code`: una diferencia
significa que el *lock* está desfasado, nunca que PyPI publicó algo mientras tanto.
**Actualizar dependencias es deliberado:** se mueve esa fecha, se regeneran los *locks*, se
ejecutan los gates y se revisa el diff.

#### Instalar respetando el *lock*

Donde el *lock* es instalable —Linux, WSL o un contenedor— el procedimiento que **sí**
reproduce el árbol exacto es:

```sh
python -m pip install --require-hashes -r requirements-dev.lock
python -m pip install -e . --no-deps                 # opcional
```

La primera orden instala exactamente el árbol bloqueado, porque el *lock* ya enumera el
cierre transitivo completo con versión exacta y hash: `pip` no tiene nada que resolver por
su cuenta, y si lo tuviera, abortaría. La segunda usa `--no-deps` de forma **explícita**
para registrar el proyecto local sin volver a instalar ni resolver sus dependencias, y es
opcional: `pytest` ya importa `app` desde la raíz del repositorio sin instalarlo.

#### Por qué en Windows no se puede, y qué se hace en su lugar

**Los dos *locks* son artefactos de Linux por construcción.** `uv` resuelve para una sola
plataforma y **aplana los marcadores de entorno** al escribirlos, así que ambos archivos
listan `uvloop==0.22.1` sin condición. Pero `uvicorn[standard]` lo declara como
`uvloop>=0.15.1; sys_platform != 'win32'`, y `uvloop` **no publica ninguna distribución
para Windows** (49 archivos en la versión 0.22.1, 0 de Windows). Comprobado el 2026-09-10:
`pip install --require-hashes -r requirements-dev.lock` en Windows falla al intentar
construir ese `sdist`.

Por eso, en Windows la única vía es `pip install -e ".[dev]"`, y **hay que saber lo que
es**: una resolución libre desde `pyproject.toml`, no el árbol bloqueado. Las versiones
directas quedan fijadas con `==` y la cota de `anyio` se respeta, pero las transitivas
pueden diferir del *lock*.

**Alcance de la garantía de R-14, sin ambigüedad:**

| Entorno | Instala con | ¿Árbol bloqueado? |
| --- | --- | --- |
| Imagen Docker | `requirements.lock` + `--require-hashes` | **Sí** |
| CI | `requirements-dev.lock` + `--require-hashes` | **Sí** |
| Linux / WSL / contenedor | `requirements-dev.lock` + `--require-hashes` | **Sí** |
| Windows | `pip install -e ".[dev]"` | **No**, resolución libre |

El `.venv` de Windows es una comodidad de desarrollo, **no la referencia**. La autoridad
sobre lo que se despliega son la imagen y la CI, que sí instalan desde el *lock*. Quien
necesite reproducir el árbol exacto en su máquina, que use WSL o el contenedor.

> Hasta `Task/020` existían además `requirements.txt` y `requirements-dev.txt`, que
> repetían a mano las mismas dependencias directas sin transitivas ni hashes. Eran una
> segunda fuente manual que ya había divergido, así que `Task/020` los sustituyó por estos
> dos *locks* y cerró **R-14**.

## 6. Configuración

Toda la configuración se lee de **variables de entorno** con el prefijo `BLOG_`, se valida
al arrancar y **falla rápido** si falta algo obligatorio. La referencia completa, con
valores ficticios, está en [`.env.example`](.env.example).

| Variable | Obligatoria | Por defecto | Propósito |
| --- | :---: | --- | --- |
| `BLOG_DATABASE_URL` | **Sí** | — | Conexión a PostgreSQL. |
| `BLOG_APP_NAME` | No | `personal-blog-backend` | Nombre del servicio. |
| `BLOG_APP_ENV` | No | `local` | `local`, `test` o `production`. |
| `BLOG_APP_DEBUG` | No | `false` | Modo depuración. Prohibido en `production`. |
| `BLOG_API_V1_PREFIX` | No | `/api/v1` | Prefijo de la API versionada. |
| `BLOG_PUBLIC_SITE_BASE_URL` | **Sí** | — | Origen público del **sitio**, sin barra final. Lo usa `sitemap.xml` para emitir URL absolutas. Sin él el proceso no arranca. |
| `BLOG_LOG_LEVEL` | No | `INFO` | Nivel de log. |
| `BLOG_LOG_FORMAT` | No | `json` | `json` o `text`. |
| `BLOG_DATABASE_POOL_SIZE` | No | `5` | Tamaño del pool. |
| `BLOG_DATABASE_POOL_MAX_OVERFLOW` | No | `5` | Conexiones adicionales. |
| `BLOG_DATABASE_POOL_RECYCLE_SECONDS` | No | `1800` | Reciclado de conexiones. |
| `BLOG_DATABASE_CONNECT_TIMEOUT_SECONDS` | No | `10` | Tiempo máximo de conexión. |
| `BLOG_DATABASE_ECHO` | No | `false` | Registro de SQL. Prohibido en `production`. |
| `BLOG_STORAGE_BUCKET` | **Sí** | — | Bucket de los medios. Sin él el proceso no arranca. |
| `BLOG_STORAGE_PROVIDER` | No | `minio` | `minio` o `s3`. `minio` está **prohibido** en `production`. |
| `BLOG_STORAGE_REGION` | No | `us-east-1` | Región declarada al firmar. |
| `BLOG_STORAGE_ENDPOINT_URL` | Con `minio` | — | Endpoint **operativo**: el que usa el backend. Con `s3` se omite en producción. |
| `BLOG_STORAGE_ACCESS_ENDPOINT_URL` | No | el operativo | Endpoint **de acceso**: el anfitrión que aparece en el enlace temporal. Solo hace falta cuando el consumidor del enlace no ve el mismo anfitrión que el backend, que es el caso en Docker. |
| `BLOG_STORAGE_ACCESS_KEY` | Con `minio` | — | Clave de acceso. Con `s3` la aporta el rol de la Lambda. |
| `BLOG_STORAGE_SECRET_KEY` | Con `minio` | — | Secreto. **Nunca se imprime**: `SecretStr` y fuera de `repr`. |
| `BLOG_STORAGE_ACCESS_TTL_SECONDS` | No | `900` | Validez del enlace temporal de una imagen (60..604800). |

> **Por qué el backend necesita el origen del SITIO.** El sitemap enumera URL del sitio
> público, no del API: listar `https://api.ejemplo.test/articulos/x` sería falso, porque
> esa dirección no sirve la página. Y no se puede deducir de la petición —`Host` lo
> escribe el cliente y, tras un proxy o API Gateway, nombra el API—. Con la topología
> **D-15**, sitio y API viven en dominios distintos. **No fija ningún dominio:** el
> concreto es la decisión **D-07**, abierta hasta `Task/035`.
>
> **Por qué hay dos endpoints.** Dentro de Docker Compose el backend alcanza
> MinIO como `http://minio:9000`, pero el enlace que devuelve la API lo consume
> el **navegador del host**, que no resuelve ese nombre. Y no puede corregirse
> después: el anfitrión forma parte de la firma SigV4, así que reescribirlo
> produce `403 SignatureDoesNotMatch`. El enlace se firma contra
> `BLOG_STORAGE_ACCESS_ENDPOINT_URL` desde el principio. Ejecutando el backend
> directamente en el host los dos coinciden y la segunda variable se omite.

**`.env` está ignorado por Git y nunca se versiona.** En la nube, estas mismas variables
provienen de AWS SSM Parameter Store.

## 7. Estructura

```
app/
├── main.py                    create_app() y la instancia ASGI
├── api/
│   └── health.py              endpoints técnicos
├── modules/                   módulos de negocio
│   ├── models.py              registro único de los modelos ORM
│   ├── posts/                 domain + application + infrastructure + presentation
│   ├── book_reviews/          domain (con valoración) + application + infra + presentation
│   ├── videos/                igual, sin Markdown y sin despublicación
│   ├── projects/              igual, con el estado del trabajo aparte del de publicación
│   ├── profile/               application + infrastructure + presentation (singleton)
│   ├── tags/                  application + infrastructure + presentation
│   ├── media/                 domain + application + infrastructure + presentation
│   ├── authentication/        domain + application + infrastructure + presentation
│   └── audit/                 domain (puertos y catálogo) + infrastructure
└── shared/
    ├── configuration/         configuración tipada y validada
    ├── logging/               log estructurado en JSON
    ├── errors/                jerarquía de errores y su traducción a HTTP
    ├── pagination/            parámetros y envoltura de colección paginada
    ├── slug/                  formato y generación del slug (`app/shared/slug.py`)
    ├── reloj/                 fuente del instante actual (`app/shared/reloj.py`)
    ├── storage/               ObjectStorage, MinIOStorage y S3Storage
    └── database/              base declarativa, mixins, tipos, motor y sesiones
alembic/                       migraciones
tests/unit/                    dominio y aplicación: rápidas, sin infraestructura
tests/contract/                contratos HTTP y de ObjectStorage
tests/integration/             pruebas que requieren PostgreSQL real (y MinIO)
tests/                         resto de pruebas unitarias (fundación, Task/005)
```

La división primaria es **por dominio, no por capa técnica**, y las capas de cada módulo se
crean **solo cuando resuelven un problema real**: ver
[ADR-004](../personal-blog-infra/docs/adr/ADR-004-modular-monolith.md) y
[software-architecture.md](../personal-blog-infra/docs/architecture/software-architecture.md).

**El dominio es Python plano.** Ningún módulo `domain` importa FastAPI, SQLAlchemy ni
Alembic, y `tests/unit/test_independencia_del_dominio.py` lo comprueba importando cada uno
en un intérprete limpio.

### 7.1 Modelo de datos

El modelo físico del MVP —tablas, claves, restricciones, índices y el reparto de
invariantes entre dominio, PostgreSQL y tareas futuras— está documentado en
[data-model.md](../personal-blog-infra/docs/architecture/data-model.md). El modelo
**conceptual** sigue siendo
[CONTENT_MODEL.md](../personal-blog-infra/docs/product/CONTENT_MODEL.md).

## 8. Endpoints

| Método | Ruta | Propósito |
| --- | --- | --- |
| `GET` | `/health` | Vivacidad del proceso. No comprueba dependencias. |
| `GET` | `/sitemap.xml` | Sitemap del sitio público, desde el contenido publicado (`Task/016`). |
| `GET` | `/openapi.json` | Especificación OpenAPI generada. |
| `GET` | `/docs` | Documentación interactiva. |

`/health` y `/sitemap.xml` quedan **fuera** de `/api/v1` a propósito: el prefijo versiona el
contrato de datos con el frontend, mientras que la sonda de vivacidad la consume la
plataforma y el sitemap un *crawler*. Ninguno debe cambiar de ruta cuando el contrato pase
a `v2`.

`GET /sitemap.xml` responde `application/xml` con las rutas estáticas del sitio más el
contenido `published` de artículos, reviews y proyectos. **El contenido en borrador o
archivado nunca aparece** (requisito **E-08**): reutiliza el mismo filtro de estado que
protege los listados públicos, y está fijado por prueba contra PostgreSQL real. Las URL son
del **sitio**, no del API, y se componen con `BLOG_PUBLIC_SITE_BASE_URL`.

`GET /ready` —la comprobación real de PostgreSQL y del almacenamiento— corresponde a
`Task/017`. Los recursos de contenido llegan en `Task/009`.

## 9. Migraciones

```powershell
alembic current            # revisión aplicada
alembic history --verbose  # historial
alembic upgrade head       # aplicar
alembic downgrade -1       # revertir la última
```

La URL de conexión **no** está en `alembic.ini`: `alembic/env.py` la obtiene de la
configuración de la aplicación, que la lee del entorno.

La migración `0001` es **fundacional y no crea objetos**: establece el control de versiones
del esquema. La migración `0002` (`Task/008`) crea el modelo de datos completo del MVP: 14
tablas, sus restricciones e índices. **No inserta ningún dato**: el perfil y el
administrador contienen datos personales reales, que no se versionan.

Toda migración debe aplicar **y** revertir. El ciclo `upgrade` → `downgrade` → `upgrade` se
verifica contra PostgreSQL real en `tests/integration/test_migrations.py`, y
`tests/integration/test_esquema_fisico.py` comprueba además que el esquema aplicado no se
desvía del modelo (`compare_metadata`).

## 10. Pruebas y calidad

```powershell
pytest                      # suite completa (la integración se omite sin PostgreSQL)
pytest --cov                # con cobertura
pytest -m integration       # solo integración
pytest -W error             # ninguna advertencia puede pasar inadvertida
ruff check .                # lint
ruff format --check .       # formato
mypy                        # tipado estático (modo strict)
```

### 10.1 Integración: base de datos **dedicada de pruebas**

Las pruebas de `tests/integration/` necesitan PostgreSQL y son **destructivas**: ejecutan
`alembic downgrade base`, que revierte el esquema entero.

> **Nunca apuntes esta variable a `personal_blog`**, la base cotidiana de desarrollo. Desde
> `Task/008` contendrá el contenido real del blog y un `downgrade base` lo destruiría.
> *(Corregido en `Task/005.6`: este README indicaba aquí `.../personal_blog`.)*

Se activan definiendo la variable hacia la base **de pruebas**:

```powershell
$env:PERSONAL_BLOG_TEST_DATABASE_URL = "postgresql://<usuario>:<clave>@127.0.0.1:55432/personal_blog_test"
```

Crear y **marcar** esa base es un paso previo, descrito en el
[runbook del entorno local §9](../personal-blog-infra/docs/runbooks/local-environment.md).
La marca no es opcional: la suite se niega a ejecutarse contra una base que no la lleve.

Comportamiento, sin ambigüedad posible:

| Situación | Resultado |
| --- | --- |
| Variable **no definida** | La integración se **omite** (`SKIP`). La suite sigue siendo ejecutable sin Docker. |
| Variable definida y todo correcto | La integración **se ejecuta**. |
| Variable definida pero PostgreSQL no responde, o las credenciales son incorrectas | **FALLA.** Nunca se degrada a `skip`: eso dejaría la suite verde justo cuando el acceso a datos está roto. |
| Destino sin sufijo `_test` o sin la marca de pruebas | **FALLA** antes de ejecutar nada. |

Regla completa:
[BACKEND_TESTING_STRATEGY §8.3](../personal-blog-infra/docs/project-management/BACKEND_TESTING_STRATEGY.md).

### 10.2 Integración: almacenamiento de objetos **de pruebas**

Desde `Task/010`, las pruebas de contrato de `ObjectStorage` y las de medios
necesitan el MinIO del entorno local. Se activan con tres variables:

```powershell
$env:PERSONAL_BLOG_TEST_STORAGE_ENDPOINT_URL = "http://127.0.0.1:9000"
$env:PERSONAL_BLOG_TEST_STORAGE_ACCESS_KEY   = "<MINIO_ROOT_USER del .env de infra>"
$env:PERSONAL_BLOG_TEST_STORAGE_SECRET_KEY   = "<MINIO_ROOT_PASSWORD del .env de infra>"
```

Mismas dos reglas que con PostgreSQL: **sin la variable del endpoint se omiten;
con ella, cualquier fallo es `FAIL`**, nunca `skip`.

> **Estas pruebas CREAN Y BORRAN un bucket entero.** No hace falta preparar
> nada: la suite crea el suyo, con el prefijo `personal-blog-test-`, y lo
> destruye al terminar. **`BLOG_STORAGE_BUCKET` nunca es alcanzable como
> destino**, así que el bucket de desarrollo no corre riesgo.

La guarda es *fail-closed* y comprueba tres cosas antes de tocar nada:

| Barrera | Regla |
| --- | --- |
| Anfitrión | Solo `localhost`, `127.0.0.1` y equivalentes. Un endpoint remoto —**Amazon S3 incluido**— es un fallo, no un aviso |
| Bucket | Lo crea la propia suite, con nombre único y prefijo inequívoco |
| Borrado | Vuelve a comprobar el prefijo justo antes de borrar |

El bucket de la **aplicación** (`personal-blog-media`) es otra cosa y se crea
una vez, a mano:
[runbook del entorno local §10](../personal-blog-infra/docs/runbooks/local-environment.md).

El proyecto **no silencia advertencias**: no hay `filterwarnings` en `pyproject.toml`, y
`pytest -W error` termina con **0 warnings**. La CI ejecuta la suite con `-W error`, así que
esa propiedad se comprueba en cada ejecución en lugar de quedarse en una afirmación.

El cliente de pruebas es **`httpx2`**, que es el que `starlette.testclient` exige desde
Starlette 1.3; con el `httpx` clásico el import emite `StarletteDeprecationWarning` y
`-W error` falla. Si eso ocurre, el entorno tiene dependencias antiguas: reinstálalas por
la vía que corresponda a tu sistema, según la tabla de [§5.1](#51-dependencias-una-fuente-manual-y-dos-locks-generados).

`Task/020` encontró un segundo caso de la misma familia al resolver las dependencias en
Linux sin *lock*: **`anyio` 4.15.0 marcó obsoleto el alias `anyio.abc.BlockingPortal`** y
`starlette.testclient` lo sigue usando, de modo que `pytest -W error` ni siquiera llegaba a
recolectar. Como `starlette` 1.6.0 es la última publicada y no hay corrección aguas arriba,
`pyproject.toml` acota `anyio<4.15` —con la medición y la condición de retirada escritas
junto a la dependencia— en lugar de callar la advertencia. Es el mismo criterio con el que
`Task/005` sustituyó `httpx` por `httpx2`.

### 10.3 Integración continua

[`.github/workflows/ci-backend.yml`](.github/workflows/ci-backend.yml) ejecuta el workflow
**CI Backend** en cada `push` y cada `pull_request`, sin filtros de rama ni de ruta, con
`permissions: contents: read` y un único job en `ubuntu-24.04`.

Los gates, en orden: *lock* al día, instalación con `--require-hashes`, `pip check`,
formato, lint, tipos, migraciones sobre PostgreSQL real, la suite completa con `-W error`,
auditoría de dependencias con `pip-audit`, construcción de la imagen y escaneo con Trivy.
PostgreSQL y MinIO son **efímeros del propio runner**: nacen y mueren con él, no usan
ningún secreto del proyecto y no tocan nada del entorno local.

**Aceptación temporal vigente: Pillow 13.0.0, CVE-2026-137940 (MEDIUM). No está corregido.**

| | |
| --- | --- |
| Riesgo | Una división o un módulo de `ImageMath` con `INT32_MIN` entre −1 termina el proceso. La aplicación no usa `ImageMath` |
| Motivo | Recuperar la CI: no hay versión corregida publicada. La aceptó el propietario el 2026-12-27 |
| Revisión | 2027-01-02 |
| Vence | Después del 2027-01-09 (UTC) |
| Corrección esperada | Pillow 13.1.0, prevista para el 2027-01-02 |

[`scripts/auditar_dependencias.py`](scripts/auditar_dependencias.py) compara el CVE, el paquete, la
severidad, la versión instalada, la versión corregida y el artefacto —los dos *locks* y la imagen—, e
imprime el hallazgo en cada ejecución. La CI vuelve a fallar si la aceptación vence, si aparece otro
hallazgo o si cambia cualquiera de esos datos, incluida la publicación de una versión corregida. Una CI
verde no autoriza un despliegue: el gate de Lambda de `personal-blog-infra` no usa esta aceptación.

Para adoptar la corrección, en un mismo cambio: fijar la versión en `pyproject.toml`, mover
`FECHA_DE_PILLOW` y regenerar los *locks* con `scripts/generar-locks.sh`, y retirar la entrada de
`ACEPTACIONES` junto con esta nota y su prueba.

La suite corre **secuencial a propósito**. No es seguro repartirla entre procesos que
compartan la misma base de datos —**R-37**—, así que el workflow no usa `matrix`, ni
`pytest-xdist`, ni particiones. El bloque `concurrency` cancela ejecuciones superadas de la
misma referencia, que es otra cosa: cada ejecución tiene su propio PostgreSQL.

### Marcas de tiempo

Los logs se emiten **siempre en UTC**, con la forma `2026-08-11T20:15:30.123Z`, en Windows y
dentro del contenedor por igual: la conversión es explícita y no depende de la zona horaria
del sistema ni de la variable `TZ`. En una máquina de desarrollo en UTC−6, la marca del log
**no** coincide con el reloj de la pantalla, y es lo correcto.
`tests/test_logging_utc.py` lo verifica con instantes conocidos.

## 11. Empaquetado

### 11.1 Imagen Docker — ejecución local

```powershell
docker build -t personal-blog-backend:local .

docker run --rm -p 127.0.0.1:8000:8000 `
  --network personal-blog-local-data `
  -e "BLOG_DATABASE_URL=postgresql://<usuario>:<clave>@personal-blog-local-postgres:5432/personal_blog" `
  personal-blog-backend:local
```

La imagen usa una versión de parche fija de Python, ejecuta como **usuario sin
privilegios** y trae un `HEALTHCHECK` contra `/health`. **No contiene secretos**: las
credenciales se inyectan en tiempo de ejecución.

La incorporación del backend al Docker Compose del entorno corresponde a `Task/007`.

### 11.2 Artefacto ZIP para AWS Lambda (`Task/024`)

**La imagen Docker de arriba no es el destino de producción.** Producción es AWS Lambda
con un **artefacto ZIP** (ADR-003), y lo construye `scripts/empaquetar_lambda.py`.

Por qué existe una herramienta y no un puñado de comandos: el backend se desarrolla en
**Windows** y **13 de sus 41 distribuciones de ejecución traen binarios nativos**. Copiar
un `.venv` de Windows a un ZIP produce un paquete que **no arranca en Lambda**, y ese
fallo no se ve hasta la nube. Por eso las dependencias se instalan **siempre dentro de
Linux**, en la imagen oficial del runtime de Lambda **fijada por digest**: Windows
orquesta Docker, pero nunca aporta bytes al artefacto.

**Requisito: Docker.** No hace falta cuenta de AWS, ni credenciales, ni AWS CLI:
`public.ecr.aws` es un registro público de contenedores y ningún paso contacta con AWS.

```powershell
# Dos construcciones independientes, en directorios distintos
python scripts/empaquetar_lambda.py construir --destino lambda_package/A
python scripts/empaquetar_lambda.py construir --destino lambda_package/B

# Reproducibilidad: mismos bytes, mismo SHA-256, mismo manifiesto
python scripts/empaquetar_lambda.py comparar lambda_package/A lambda_package/B

# Revalidación leyendo SOLO el ZIP
python scripts/empaquetar_lambda.py verificar lambda_package/A

# El handler responde desde el ZIP, en un proceso Linux aislado
python scripts/empaquetar_lambda.py ejecutar-aislado lambda_package/A

# El aislamiento del harness es real, no declarado
python scripts/empaquetar_lambda.py control-negativo lambda_package/A
```

`construir` deja en el directorio de destino el ZIP, su `.sha256`, el `manifiesto.json`
—determinista: sin reloj ni rutas locales— y un `construccion.json` con la metadata
variable. **Nada de eso se versiona**: `lambda_package/` y `*.zip` están en `.gitignore`.

| Propiedad | Valor |
| --- | --- |
| *Handler* | `app.lambda_handler.handler` |
| *Layout* | `app/` **directamente en la raíz**; sin prefijo `python/` (eso es de *layers*) |
| Runtime destino | Python 3.12, `linux/amd64` |
| Dependencias | `requirements.lock` con `--require-hashes --only-binary=:all: --no-compile` |
| Determinismo | fecha `1980-01-01`, permisos `0644`, orden lexicográfico, DEFLATE fijo, sin *bytecode* |

**Alcance de la garantía de reproducibilidad.** Vale con las mismas fuentes, los mismos
*locks*, los mismos artefactos de dependencias, las mismas herramientas fijadas y el mismo
entorno de construcción controlado. **No** se promete que PyPI conserve los archivos
indefinidamente ni reproducibilidad universal en cualquier máquina o herramienta.

**Sobre las cuotas de Lambda.** El proyecto se mantiene por debajo de **50 MB
comprimido** y **250 MB descomprimido**. Los 50 MB son el límite de **carga directa** por
la API, la SDK o la consola: un paquete mayor se despliega desde Amazon S3. Este
repositorio **no** afirma que Lambda prohíba todo ZIP mayor de 50 MB.

Desplegar el artefacto es de `Task/025`; medir su arranque en frío real, de `Task/032`.

---

## 12. Estrategia de ramas

| Rama | Propósito |
| --- | --- |
| `main` | Versión estable o liberable. **Única base permitida de las ramas Task.** |
| `dev` | **Solo integración** de tareas aprobadas. **Nunca base de una Task.** |
| `Task/<numero>-<nombre>` | Trabajo aislado de una tarea, creado **desde `main`**. |

> **Invariante crítico:** toda rama `Task/<...>` nace desde `main` actualizado y limpio.
> `dev` nunca es base de una Task. Motivo y validaciones:
> [WORKFLOW §2.1](../personal-blog-infra/docs/project-management/WORKFLOW.md).

Una tarea que afecta a varios repositorios usa **el mismo nombre de rama** en todos, y
**todas nacen de `main`**. No se hace merge automático hacia `main`.

## 13. Fuente de verdad de la planificación

Toda la planificación vive en **`personal-blog-infra`**. Este README no la duplica.

| Qué buscas | Dónde está |
| --- | --- |
| Roadmap completo | [`docs/project-management/ROADMAP.md`](../personal-blog-infra/docs/project-management/ROADMAP.md) |
| Estado actual y tareas pendientes | [`docs/project-management/STATUS.md`](../personal-blog-infra/docs/project-management/STATUS.md) |
| Proceso de trabajo | [`docs/project-management/WORKFLOW.md`](../personal-blog-infra/docs/project-management/WORKFLOW.md) |
| Definición de terminado | [`docs/project-management/DEFINITION_OF_DONE.md`](../personal-blog-infra/docs/project-management/DEFINITION_OF_DONE.md) |
| Decisiones arquitectónicas | [`docs/adr/`](../personal-blog-infra/docs/adr/) |

*(Los enlaces relativos asumen que los tres repositorios están clonados como carpetas
hermanas dentro del mismo directorio de trabajo.)*

## 14. Tareas previstas para este repositorio

`Task/005`, `Task/008`, `Task/009`, `Task/010`, `Task/011`, `Task/012`, `Task/023`,
`Task/024`, `Task/038`, y participación en `Task/007`, `Task/016`, `Task/017`,
`Task/018`, `Task/022`, `Task/036`, `Task/040`.

## 15. Contribución

Ver [CONTRIBUTING.md](CONTRIBUTING.md).
