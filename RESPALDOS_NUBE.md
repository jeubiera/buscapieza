# Copia de los respaldos en Google Drive

> **En este servidor** el remoto de Drive se llama `g_drive` (no `gdrive`): donde la guía dice
> `gdrive`, usa `g_drive`. Lo que el respaldo necesita es el remoto cifrado **`buscatodord-nube`**.

El respaldo diario (`scripts\respaldar_db.py`, tarea **BuscatodoRD-Respaldo**) guarda la base de datos en
`C:\BuscatodoRD\backups`. Si el disco del servidor falla o le entra un virus, se pierden la base **y** sus
respaldos. Con esta configuración, cada respaldo se sube además a Google Drive **cifrado**: aunque alguien
entre a la cuenta de Gmail, no puede leer los datos de los usuarios.

Se usa **rclone** (gratis), que funciona como tarea del sistema sin que nadie tenga la sesión abierta.
Se configura **una sola vez**, en el servidor, desde una **PowerShell como administrador**.

---

## 1. Cuenta de Google

1. Crea la cuenta `buscatodord@gmail.com`.
2. Actívale la **verificación en dos pasos** (Cuenta de Google → Seguridad).

## 2. Descargar rclone

1. Entra a <https://rclone.org/downloads/> y descarga **Windows → Intel/AMD - 64 Bit** (un `.zip`).
2. Crea la carpeta `C:\rclone` y copia ahí **solo** el archivo `rclone.exe` del zip.

## 3a. Acceso propio a Google Drive (client_id)

El acceso compartido que rclone trae por defecto **se retira en 2026** (rclone lo avisa con un `NOTICE`).
Hay que crear uno propio, con la cuenta **buscatodord@gmail.com**:

1. <https://console.cloud.google.com> → **Proyecto nuevo** `BuscatodoRD Respaldos`.
2. **APIs y servicios → Biblioteca → Google Drive API → Habilitar**.
3. **Pantalla de consentimiento de OAuth**: tipo **Externo**, nombre `BuscatodoRD Respaldos`, correos
   buscatodord@gmail.com. En **Público** pulsa **Publicar app / Pasar a producción**.
   ⚠️ Si se queda en "Prueba", Google corta el acceso **cada 7 días** y los respaldos fallan cada semana.
4. **Credenciales → Crear credenciales → ID de cliente de OAuth → App de escritorio**.
5. Copia el **ID de cliente** y el **Secreto del cliente**: se usan en el paso 3.

## 3. Conectar Google Drive (remoto `gdrive`)

```powershell
New-Item -ItemType Directory -Force C:\BuscatodoRD\secrets
C:\rclone\rclone.exe config --config C:\BuscatodoRD\secrets\rclone.conf
```

Responde así (lo que no aparece aquí, déjalo vacío y pulsa Enter):

| Pregunta | Respuesta |
|---|---|
| `n/s/q>` | `n` (nuevo remoto) |
| `name>` | `gdrive` |
| `Storage>` | `drive` (Google Drive) |
| `client_id>` / `client_secret>` | los del paso 3a |
| `scope>` | `drive.file` (rclone solo ve lo que él mismo sube) |
| `service_account_file>` | Enter |
| `Edit advanced config?` | `n` |
| `Use web browser to automatically authenticate?` | `y` → se abre el navegador: entra con **buscatodord@gmail.com** y pulsa **Permitir** (si dice "Google no verificó esta app": **Avanzado → Ir a BuscatodoRD Respaldos**, es tu propia app) |
| `Configure this as a Shared Drive?` | `n` |
| `Keep this "gdrive" remote?` | `y` |

> Si el servidor no tiene navegador: en otra PC con rclone ejecuta `rclone authorize "drive"`, inicia sesión
> allí y pega en el servidor el texto que te muestra.

## 4. Capa de cifrado (remoto `buscatodord-nube`)

Sin salir de `rclone config`:

| Pregunta | Respuesta |
|---|---|
| `n/s/q>` | `n` |
| `name>` | `buscatodord-nube` (**exactamente** este nombre) |
| `Storage>` | `crypt` |
| `remote>` | `gdrive:BuscatodoRD` |
| `filename_encryption>` | `standard` |
| `directory_name_encryption>` | `true` |
| `Password or pass phrase for encryption` | `g` (generar) → `128` → **anota la contraseña que muestra** → `y` |
| `Password or pass phrase for salt` | `g` → `128` → **anótala también** → `y` |
| `Edit advanced config?` | `n` |
| `Keep this "buscatodord-nube" remote?` | `y` |
| `n/s/q>` | `q` (salir) |

> ⚠️ **Guarda las dos contraseñas fuera del servidor** (en papel en un lugar seguro o en un gestor de
> contraseñas). Sin ellas, **los respaldos de Drive no se pueden abrir**. Si el servidor se pierde, son lo único
> que permite recuperarlos.

## 5. Proteger el archivo de configuración

Contiene el acceso a Drive y las contraseñas de cifrado: solo Administradores y SYSTEM pueden leerlo
(igual que el `.env`).

```powershell
icacls C:\BuscatodoRD\secrets /inheritance:r /grant:r '*S-1-5-32-544:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F'
```

La carpeta `secrets` no se toca al actualizar BuscatodoRD.

## 6. Probar

```powershell
cd C:\BuscatodoRD
.\venv\Scripts\python.exe scripts\respaldar_db.py
```

Debe terminar con:

```
✓ Respaldo: C:\BuscatodoRD\backups\buscapieza_AAAAMMDD_HHMM.dump (... KB)
✓ Copia en la nube: buscatodord-nube:respaldos/buscapieza_AAAAMMDD_HHMM.dump
```

En el panel, **Configuración → Respaldos** mostrará la última copia. En Google Drive verás una carpeta
`BuscatodoRD` con nombres sin sentido: es normal, están cifrados.

Desde ese momento la tarea diaria sube cada respaldo sola. Si falla, aparece un aviso 💾 en la campanita; si
pasan más de 48 h sin copia, queda como pendiente hasta que se resuelva.

---

## Qué se sube

- `respaldos/`: cada respaldo de la base. En Drive se guardan **60 días** (`RESPALDOS_NUBE_DIAS` en el `.env`).
- `fotos/`: las fotos guardadas en el disco del servidor (`static\uploads`), si las hay. Las que están en
  Cloudinary ya viven en la nube.

## Restaurar desde Drive

```powershell
# Ver los respaldos disponibles
C:\rclone\rclone.exe ls buscatodord-nube:respaldos --config C:\BuscatodoRD\secrets\rclone.conf

# Bajar uno (se descifra solo)
C:\rclone\rclone.exe copy buscatodord-nube:respaldos/buscapieza_AAAAMMDD_HHMM.dump C:\restaurar --config C:\BuscatodoRD\secrets\rclone.conf

# Cargarlo en PostgreSQL (detén antes la aplicación)
pg_restore -h localhost -U buscapieza -d buscapieza --clean --if-exists C:\restaurar\buscapieza_AAAAMMDD_HHMM.dump
```

**Si el servidor se perdió:** instala BuscatodoRD en el equipo nuevo y repite los pasos 2 a 4 con la misma
cuenta de Google y **las mismas dos contraseñas** que anotaste. Así rclone puede leer lo que ya está en Drive.

Una vez al mes conviene probar que un respaldo se puede bajar y restaurar en una base de prueba.
