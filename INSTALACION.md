# Instalación de BuscatodoRD en un servidor Windows con Cloudflare Tunnel

Guía para dejar la aplicación funcionando en un servidor Windows, publicada en tu dominio
a través de un túnel de Cloudflare (sin abrir puertos en el router ni en el firewall).

```
Internet ──https──▶ Cloudflare ──túnel──▶ cloudflared (servicio) ──▶ http://localhost:5050 ──▶ BuscatodoRD
```

---

## 1. Antes de empezar

| Necesitas | Detalle |
|---|---|
| Windows 10/11 o Windows Server 2016+ | Con una cuenta de administrador |
| **PostgreSQL 14 o superior** | https://www.postgresql.org/download/windows/ — durante la instalación **apunta la contraseña del usuario `postgres`** |
| **Tu dominio en Cloudflare** | El dominio (p. ej. `buscatodo.com.do`) tiene que estar añadido a tu cuenta de Cloudflare con sus DNS gestionados por Cloudflare |
| Python 3.12 y cloudflared | Si no están, el instalador ofrece instalarlos con `winget` |

> **Dominios `.do`:** se compran en NIC.DO. Después, en el panel de NIC.DO cambia los
> *nameservers* a los dos que te indique Cloudflare al añadir el dominio.

---

## 2. Instalar

1. Copia `BuscatodoRD-AAAAMMDD-xxxxxxx.zip` al servidor y **descomprímelo** (p. ej. en `C:\Instaladores\BuscaPieza`).
2. Doble clic en **`INSTALAR-SERVIDOR.bat`** (pedirá permisos de administrador).
3. Responde al asistente:
   - **Dominio público**: el hostname que publicará el túnel, p. ej. `buscatodo.com.do`
   - **Email y contraseña del admin**
   - **WhatsApp del broker** y nombre del negocio
   - Integraciones (Green API, Cloudinary): opcionales, se pueden poner luego en *Admin → Configuración*
   - **Contraseña de `postgres`**: la del instalador de PostgreSQL (no se guarda)
4. En el paso del túnel (8/8), si el servidor **no** tiene ya un túnel:
   1. Entra en https://one.dash.cloudflare.com → **Networks → Tunnels → Create a tunnel → Cloudflared**
   2. Nombre: `buscatodo` → en *Install and run a connector* elige **Windows**
   3. Copia el comando que aparece (`cloudflared.exe service install eyJ...`) y **pégalo en el instalador**
   4. Pulsa *Next* y en **Public Hostname** pon:
      - *Subdomain*: vacío (o `app` si usarás `app.tudominio`) · *Domain*: tu dominio
      - *Service*: **HTTP** · *URL*: **`localhost:5050`**
   5. *Save tunnel*

   Si el servidor **ya** tiene un túnel (por ejemplo, de otro sitio web), el instalador no instala otro:
   añade un *Public Hostname* nuevo a ese túnel con los datos de arriba.

Al terminar verás un resumen con la URL pública. La instalación queda en **`C:\BuscatodoRD`**
(para otra carpeta: `INSTALAR-SERVIDOR.bat -Destino D:\BuscatodoRD`).

---

## 3. Qué queda instalado

| Componente | Dónde / cómo |
|---|---|
| Aplicación | `C:\BuscatodoRD` (servidor waitress en `127.0.0.1:5050`, no accesible desde fuera salvo por el túnel) |
| Arranque automático | Tarea programada **BuscatodoRD-Servidor** (al iniciar Windows, cuenta SYSTEM). Si el proceso cae, `scripts\supervisor.py` lo relanza |
| Túnel | Servicio de Windows **cloudflared** |
| Base de datos | PostgreSQL, base y usuario `buscatodo` (contraseña aleatoria guardada en `.env`) |
| Configuración | `C:\BuscatodoRD\.env` (solo legible por Administradores y SYSTEM) |
| Respaldos | Tarea **BuscatodoRD-Respaldo**, diaria a las 02:30 → `C:\BuscatodoRD\backups` (se guardan 14 días) |
| Logs | `C:\BuscatodoRD\logs` (`app.log`, `errors.log`, `servidor-consola.log`, `supervisor.log`) |

Comprobar el estado: abre `http://127.0.0.1:5050/salud` en el servidor o `https://tudominio/salud` desde fuera
→ debe responder `{"db": true, "ok": true}`.

---

## 4. Tareas habituales

**Reiniciar la aplicación**
```powershell
Stop-ScheduledTask BuscatodoRD-Servidor; Start-ScheduledTask BuscatodoRD-Servidor
```
(o reinicia el servidor: arranca sola)

**Actualizar a una versión nueva**
1. Descomprime el paquete nuevo en una carpeta **distinta** de `C:\BuscatodoRD`
2. Doble clic en **`ACTUALIZAR.bat`**

Hace un respaldo de la base, copia el código, instala dependencias, aplica migraciones y vuelve a arrancar.
Conserva `.env`, base de datos, logs, respaldos y fotos.

**Olvidé la contraseña del admin**
```powershell
cd C:\BuscatodoRD
venv\Scripts\python -m flask --app "app:create_app" admin-password
```

**Respaldo manual / restaurar**
```powershell
cd C:\BuscatodoRD
venv\Scripts\python scripts\respaldar_db.py
# Restaurar (detén antes la app):
& "C:\Program Files\PostgreSQL\18\bin\pg_restore.exe" -h localhost -U buscatodo -d buscatodo --clean --if-exists backups\buscatodo_AAAAMMDD_HHMM.dump
```
La contraseña del usuario `buscatodo` está en `DATABASE_URL` dentro del `.env`.
Copia periódicamente la carpeta `backups` **fuera del servidor** (otro disco, nube).

**Credenciales de Firebase (push)**: guarda el JSON en `C:\BuscatodoRD\secrets\` y pon en *Admin → Configuración*
la ruta `secrets\firebase-credentials.json`. (Esa carpeta no se toca al actualizar.)

**Desinstalar** (quita las tareas; conserva archivos y base de datos)
```powershell
powershell -ExecutionPolicy Bypass -File C:\BuscatodoRD\instalador\desinstalar.ps1
```

---

## 5. Cobros en línea (opcional)

En **Admin → Configuración → Pagos en línea**:

| Forma de pago | Qué necesitas |
|---|---|
| **Transferencia** | Escribe los datos de tu cuenta. El cliente transfiere, sube la foto o PDF del comprobante y tú lo apruebas en **Admin → Pagos**. |
| **Tarjeta con Azul** | Afiliación de comercio con Azul: *MerchantId*, nombre del comercio y *AuthKey*. Prueba primero con el ambiente **Pruebas**. |
| **Tarjeta con CardNet** | Afiliación con CardNet: *MerchantNumber*, *MerchantTerminal*, *AcquiringInstitutionCode* y *MerchantType*. Valida en el **laboratorio** antes de pasar a Producción. |

- Las pasarelas vuelven a `APP_URL` (`https://tu-dominio/pagos/...`): debe ser la URL pública con **https**.
- **ITBIS**: por defecto 0 %. Cámbialo solo cuando tu contador lo confirme (en una venta se calcula sobre
  la comisión de BuscatodoRD; en un destacado, sobre el precio del plan). El recibo **no** es un comprobante fiscal (NCF).
- **Destacados**: los planes (días y precio) se editan en **Admin → Planes de destacado**.

**Envíos** (el artículo siempre lo tiene el vendedor) — en **Admin → Envíos** (icono 🚚):

1. Al pagar, el comprador elige cómo recibirlo (retiro, mensajero, encomienda, courier o flete) y el costo se
   suma al total. Las opciones "a cotizar" (fletes) te llegan a la campanita para que pongas el precio.
2. Cuando el pago se confirma, el vendedor recibe un WhatsApp para despachar: sube la **foto** del artículo y
   la **guía**. Nunca ve el teléfono del comprador (en la guía va el número de BuscatodoRD, `BROKER_WHATSAPP`).
3. El comprador confirma "Recibí mi artículo" o reporta un problema. Si no dice nada, se confirma solo a las
   72 h (configurable en **Envíos → Tarifas y plazo**).
4. Con el envío entregado, registras el **pago al vendedor** en la pestaña *Pagar al vendedor*.

Las tarifas iniciales son orientativas: ajústalas a lo que te cobran tus mensajeros y agencias.

---

## 6. Programa de referidos (opcional)

En **Admin → Referidos** (viene **desactivado**):

- Cada usuario tiene su enlace en **Mi red** (icono 👥) para compartir por WhatsApp. Quien se registra con
  ese enlace queda en su red. Si la persona abrió enlaces de varios, gana **el primero** por el que llegó.
- **Promoción**: el botón compartir de cada artículo lleva el código de quien comparte. Si alguien compra
  después de entrar por ese enlace (aunque ya tuviera cuenta), quien compartió cobra el *% por promoción*
  (10 % por defecto, en Admin → Referidos). No cobra por su propia compra ni por sus artículos, no necesita
  la meta mensual, y si además es de la red del comprador cobra solo la mayor de las dos comisiones.
  El enlace vale 30 días para ese artículo. En la ficha del admin, el interesado muestra "📣 Llegó por el enlace de…".
- Cuando alguien de la red **paga una compra**, se generan comisiones para los niveles de arriba
  (porcentajes configurables; por defecto sobre la comisión de BuscatodoRD en esa venta).
  Si la compra lleva envío, las comisiones se generan cuando el comprador lo **recibe**; si el reclamo
  termina en devolución, se reversan solas (si alguna ya se había pagado, aparece un aviso en la campanita).
- **Cierre mensual**: el día 1 pulsa *Cerrar periodo* (o prográmalo con
  `venv\Scripts\python -m flask --app app:create_app cerrar-referidos`). Quien llegó a la meta del mes cobra;
  lo demás se acumula los meses configurados y después vence.
- En *Por pagar* registras cada pago a los referidos; el usuario recibe un aviso por WhatsApp.
- Consulta con tu contador las retenciones aplicables a estos pagos.
- **Código QR y kit de promoción**: en *Mi red* cada socio tiene su QR (descargar/compartir) y el
  *Kit de promoción* con frases para WhatsApp e imágenes que llevan su QR y su código. Las frases e
  imágenes se administran en **Admin → Kit de promoción** (texto con `{link}`, `{nombre}`, `{codigo}`;
  colores o foto de fondo; ocultar/mostrar). Ahí se ve cuántos registros trajo cada material.

---

## 6b. Servicios (profesionales)

Electricistas, plomeros, maestros constructores, ingenieros, arquitectos... que BuscatodoRD asigna a los
clientes, cobrando su comisión y respondiendo por el trabajo. Menú **Servicios** (admin: icono 👷).

1. **Registro del profesional** (*Servicios → Registrarme como profesional*): especialidades, provincias,
   experiencia, cédula y certificado de no antecedentes (obligatorios), CODIA para ingenieros y arquitectos,
   certificados y fotos de trabajos. Los documentos son **privados**: solo el admin los abre (en Cloudinary con
   un enlace que vence en 10 minutos; sin Cloudinary se guardan en `privado\documentos`, que no se publica,
   no se toca al actualizar y se copia cifrado a Google Drive con el respaldo).
2. **Verificación**: *Admin → Servicios → Profesionales* → Verificar, Pedir cambios o Suspender.
3. **El cliente pide el servicio** con dirección y fotos. El profesional ve la provincia, el sector, la
   descripción y las fotos; **la dirección y el teléfono del cliente solo después del pago**.
4. **El admin asigna** un profesional (sugiere primero a los que cubren la provincia y tienen mejor
   calificación). El profesional **cotiza la mano de obra** y, si hacen falta, la **lista de materiales**
   (o el admin la anota si se la dio por teléfono).
5. **El admin fija el precio**: % sobre la mano de obra (dentro de las comisiones mínima y máxima de
   Configuración) y decide si **ofrecer los materiales comprados por BuscatodoRD** (cuánto le cuestan y a
   cuánto se los cobra al cliente). El cliente acepta **con o sin** esos materiales, o rechaza.
6. **El cliente paga a BuscatodoRD** (mismos métodos que las compras). Si eligió materiales, aparece el
   aviso "🧰 Comprar materiales".
7. El profesional marca **terminado**; el cliente **confirma** o **reclama**. Si no responde en el plazo de
   confirmación (el mismo de los envíos), se da por bueno.
8. **Reclamos, caso a caso**: el pago al profesional queda retenido; el admin escribe la resolución y elige
   *completar y pagar al profesional* o *cancelar (devolución al cliente)*.
9. **Pago al profesional**: en la ficha del servicio, cuando está completado (mano de obra, sin la comisión).

Ganancia de BuscatodoRD = lo que paga el cliente − la mano de obra − el costo de los materiales. Las
comisiones de referidos y de promoción se calculan sobre esa ganancia y nacen cuando el trabajo se completa.

---

## 6c. Seguridad de las cuentas

- **¿Olvidaste tu contraseña?** (en el inicio de sesión): se pide el correo o el teléfono y llega un código de
  6 dígitos por **WhatsApp** (vence en 15 minutos, 5 intentos). Requiere WhatsApp configurado.
- **Cambiar o recuperar la contraseña cierra la sesión en los demás dispositivos**, incluida la opción
  "recordarme".
- **Verificación en dos pasos** (icono 🛡️ → *Seguridad de la cuenta*): con Google Authenticator o Microsoft
  Authenticator. Al activarla se muestran 8 **códigos de respaldo** de un solo uso: guárdalos fuera del celular.
  La cuenta de administrador muestra un aviso hasta que la actives.
- **Si se pierde el celular y los códigos de respaldo**, desde el servidor (consola de administrador):

  ```
  cd C:\BuscatodoRD
  venv\Scripts\python -m flask --app app:create_app quitar-2fa --email correo@dominio.com
  ```

- **Vulnerabilidades en las dependencias**: `venv\Scripts\python -m pip_audit` (conviene correrlo cada mes;
  si avisa de algo, actualizar la versión en `requirements.txt`).
- **Pruebas automáticas** (antes de publicar cambios): `venv\Scripts\python -m pytest`.

---

## 7. Problemas frecuentes

| Síntoma | Qué revisar |
|---|---|
| El instalador dice que la app no responde | `C:\BuscatodoRD\logs\servidor-consola.log` y `errors.log`. Suele ser la conexión a PostgreSQL (`DATABASE_URL`) |
| `https://tudominio` da error 1033 / 502 | El servicio **cloudflared** no está en ejecución (`services.msc`) o el Public Hostname no apunta a `HTTP localhost:5050` |
| Error 404 de Cloudflare con un túnel ya existente | En su `config.yml`, la regla de BuscatodoRD debe ir **antes** de `service: http_status:404` |
| No se puede iniciar sesión | Entra siempre por `https://tudominio` (las cookies de sesión son solo HTTPS) |
| Los enlaces de WhatsApp apuntan a otro sitio | `APP_URL` en `.env` o en *Admin → Configuración* |
