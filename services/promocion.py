"""
Comisión por promoción: quién trajo cada compra con su enlace de compartir.

Al abrir un artículo con ?ref=CODIGO se guarda en la sesión {id del artículo: (código, cuándo)}.
Gana el primer enlace por el que la persona llegó a ese artículo, durante DIAS_VIGENCIA días.
Al pulsar "Me interesa" se anota el promotor en el interés; la comisión se genera cuando la compra
se paga y se entrega (services.referidos.generar_comisiones).
"""
import time

DIAS_VIGENCIA = 30
MAX_ARTICULOS = 15          # la sesión viaja en una cookie: no guardar más que esto


def _vigente(dato, ahora):
    return isinstance(dato, (list, tuple)) and len(dato) == 2 and ahora - dato[1] < DIAS_VIGENCIA * 86400


def recordar(session, pid, codigo):
    if not pid or not codigo:
        return
    ahora = int(time.time())
    guardado = {k: v for k, v in (session.get('promo') or {}).items() if _vigente(v, ahora)}
    clave = str(pid)
    if clave in guardado:          # gana el primer enlace
        return
    guardado[clave] = [codigo, ahora]
    if len(guardado) > MAX_ARTICULOS:
        for k in sorted(guardado, key=lambda k: guardado[k][1])[:len(guardado) - MAX_ARTICULOS]:
            del guardado[k]
    session['promo'] = guardado


def codigo_para(session, pid):
    dato = (session.get('promo') or {}).get(str(pid))
    return dato[0] if _vigente(dato, int(time.time())) else None


def anotar_promotor(interes, session, vendedor_id):
    """Si la persona llegó a este artículo por el enlace de alguien, lo anota como promotor
    (solo una vez: si ya tiene promotor, se conserva)."""
    if interes.promotor_id:
        return
    from services.referidos import resolver_codigo, puede_promocionar
    promotor = resolver_codigo(codigo_para(session, interes.publicacion_id))
    if puede_promocionar(promotor, interes.comprador_id, vendedor_id):
        interes.promotor_id = promotor.id
