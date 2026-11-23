// ===== BUSCATODO RD — MAIN JS =====

// Hamburger menu
const hamburger   = document.getElementById('hamburger');
const mobileMenu  = document.getElementById('mobileMenu');
if (hamburger) {
  hamburger.addEventListener('click', () => {
    mobileMenu.classList.toggle('open');
  });
}

// Auto-dismiss flash messages
document.querySelectorAll('.flash').forEach(f => {
  setTimeout(() => { f.style.opacity='0'; setTimeout(()=>f.remove(),300); }, 5000);
});

// ===== PWA: Registro del Service Worker + aviso de actualización =====
function showUpdateToast(reg) {
  const toast = document.getElementById('pwaUpdateToast');
  if (!toast) return;
  toast.hidden = false;

  document.getElementById('pwaUpdateBtn').onclick = () => {
    if (reg.waiting) reg.waiting.postMessage('SKIP_WAITING');
    toast.hidden = true;
  };
  document.getElementById('pwaUpdateClose').onclick = () => { toast.hidden = true; };
}

if ('serviceWorker' in navigator) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').then(reg => {
      if (reg.waiting && navigator.serviceWorker.controller) showUpdateToast(reg);

      reg.addEventListener('updatefound', () => {
        const fresh = reg.installing;
        if (!fresh) return;
        fresh.addEventListener('statechange', () => {
          if (fresh.state === 'installed' && navigator.serviceWorker.controller) {
            showUpdateToast(reg);
          }
        });
      });
    }).catch(err => console.log('SW error:', err));
  });

  let refreshing = false;
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (refreshing) return;
    refreshing = true;
    window.location.reload();
  });
}

// ===== PWA: Prompt de instalación (Android / Escritorio) =====
const isStandalone = window.matchMedia('(display-mode: standalone)').matches
  || window.navigator.standalone === true;

let deferredInstallPrompt = null;
const installBanner = document.getElementById('pwaInstallBanner');

window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  deferredInstallPrompt = e;
  if (isStandalone || !installBanner) return;
  const dismissedUntil = Number(localStorage.getItem('bp_install_dismissed_until') || 0);
  if (Date.now() < dismissedUntil) return;
  installBanner.hidden = false;
});

document.getElementById('pwaInstallBtn')?.addEventListener('click', async () => {
  if (!deferredInstallPrompt) return;
  installBanner.hidden = true;
  deferredInstallPrompt.prompt();
  await deferredInstallPrompt.userChoice;
  deferredInstallPrompt = null;
});

document.getElementById('pwaInstallClose')?.addEventListener('click', () => {
  installBanner.hidden = true;
  localStorage.setItem('bp_install_dismissed_until', String(Date.now() + 14 * 24 * 60 * 60 * 1000));
});

window.addEventListener('appinstalled', () => {
  if (installBanner) installBanner.hidden = true;
  deferredInstallPrompt = null;
});

// ===== PWA: instrucciones manuales para iOS (sin beforeinstallprompt) =====
(function iosInstallHint() {
  const isIos = /iphone|ipad|ipod/i.test(window.navigator.userAgent);
  const iosBanner = document.getElementById('pwaIosBanner');
  if (!isIos || isStandalone || !iosBanner) return;

  const dismissedUntil = Number(localStorage.getItem('bp_ios_dismissed_until') || 0);
  if (Date.now() < dismissedUntil) return;

  iosBanner.hidden = false;
  document.getElementById('pwaIosClose')?.addEventListener('click', () => {
    iosBanner.hidden = true;
    localStorage.setItem('bp_ios_dismissed_until', String(Date.now() + 14 * 24 * 60 * 60 * 1000));
  });
})();

// ===== CSRF: helper para peticiones fetch POST =====
window.bpCsrfToken = () => document.querySelector('meta[name="csrf-token"]')?.content || '';
window.bpFetch = (url, opts = {}) => {
  opts.headers = Object.assign({ 'X-CSRFToken': window.bpCsrfToken() }, opts.headers || {});
  opts.credentials = opts.credentials || 'same-origin';
  return fetch(url, opts);
};

// ===== Push (Firebase Cloud Messaging) =====
// Solo se carga para admin/proveedor cuando el servidor inyecta window.BP_FIREBASE
(function pushNotifications() {
  const cfg = window.BP_FIREBASE;
  if (!cfg || !('serviceWorker' in navigator) || !('Notification' in window) || !('PushManager' in window)) return;

  const FB_VERSION = '10.12.2';
  const loadScript = src => new Promise((ok, fail) => {
    const s = document.createElement('script');
    s.src = src; s.onload = ok; s.onerror = fail;
    document.head.appendChild(s);
  });

  async function registrarToken() {
    await loadScript(`https://www.gstatic.com/firebasejs/${FB_VERSION}/firebase-app-compat.js`);
    await loadScript(`https://www.gstatic.com/firebasejs/${FB_VERSION}/firebase-messaging-compat.js`);
    if (!firebase.apps.length) firebase.initializeApp(cfg.config);
    const reg = await navigator.serviceWorker.ready;
    const token = await firebase.messaging().getToken({
      vapidKey: cfg.vapidKey,
      serviceWorkerRegistration: reg,
    });
    if (!token) return;
    if (localStorage.getItem('bp_push_token') === token) return;
    const r = await window.bpFetch(cfg.tokenUrl, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ token }),
    });
    if (r.ok) localStorage.setItem('bp_push_token', token);
  }

  const botones = document.querySelectorAll('[data-push-enable]');
  const mostrarBotones = visible => botones.forEach(b => { b.hidden = !visible; });

  if (Notification.permission === 'granted') {
    registrarToken().catch(e => console.log('Push:', e));
  } else if (Notification.permission === 'default') {
    mostrarBotones(true);
    botones.forEach(b => b.addEventListener('click', async e => {
      e.preventDefault();
      const permiso = await Notification.requestPermission();
      mostrarBotones(permiso === 'default');
      if (permiso === 'granted') registrarToken().catch(err => console.log('Push:', err));
    }));
  }
})();

// ===== Compartir artículos (botones con data-compartir-url) =====
// Móvil: menú nativo del teléfono. Computadora: WhatsApp, Facebook o copiar el enlace.
(function compartirArticulos() {
  let menu = null;
  const cerrar = () => { if (menu) { menu.remove(); menu = null; } };

  async function copiar(texto, boton) {
    try { await navigator.clipboard.writeText(texto); }
    catch (e) {
      const t = document.createElement('textarea');
      t.value = texto; document.body.appendChild(t); t.select();
      try { document.execCommand('copy'); } catch (e2) {}
      t.remove();
    }
    boton.innerHTML = '<i class="fas fa-check" style="color:#065F46;"></i> ¡Enlace copiado!';
    setTimeout(cerrar, 1200);
  }

  function abrirMenu(boton, url, texto) {
    cerrar();
    const enc = encodeURIComponent;
    menu = document.createElement('div');
    menu.className = 'compartir-menu';
    menu.innerHTML =
      `<a href="https://wa.me/?text=${enc(texto + ' ' + url)}" target="_blank" rel="noopener"><i class="fab fa-whatsapp" style="color:#25D366;"></i> WhatsApp</a>` +
      `<a href="https://www.facebook.com/sharer/sharer.php?u=${enc(url)}" target="_blank" rel="noopener"><i class="fab fa-facebook" style="color:#1877F2;"></i> Facebook</a>` +
      `<button type="button" data-copiar><i class="fas fa-link"></i> Copiar enlace</button>`;
    document.body.appendChild(menu);
    menu.querySelector('[data-copiar]').addEventListener('click', e => copiar(url, e.currentTarget));
    menu.querySelectorAll('a').forEach(a => a.addEventListener('click', () => setTimeout(cerrar, 100)));
    const r = boton.getBoundingClientRect();
    const ancho = menu.offsetWidth;
    const izq = Math.min(Math.max(8, r.right - ancho), document.documentElement.clientWidth - ancho - 8);
    menu.style.left = (izq + window.scrollX) + 'px';
    menu.style.top = (r.bottom + window.scrollY + 6) + 'px';
  }

  document.addEventListener('click', async e => {
    const boton = e.target.closest('[data-compartir-url]');
    if (!boton) {
      if (menu && !menu.contains(e.target)) cerrar();
      return;
    }
    e.preventDefault();
    e.stopPropagation();
    const url = boton.dataset.compartirUrl, texto = boton.dataset.compartirTexto || '';
    const tactil = window.matchMedia('(pointer: coarse)').matches;
    if (navigator.share && tactil) {
      try { await navigator.share({ title: boton.dataset.compartirTitulo || document.title, text: texto, url }); return; }
      catch (err) { if (err && err.name === 'AbortError') return; }
    }
    if (menu) { cerrar(); return; }
    abrirMenu(boton, url, texto);
  });
  document.addEventListener('keydown', e => { if (e.key === 'Escape') cerrar(); });
  window.addEventListener('resize', cerrar);
})();
