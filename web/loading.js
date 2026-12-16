/*!
 * loading.js — Tela de carregamento curta: o tênis da galeria fica centrado (no
 * zoom, pisando no chão) sob o clima da estação ATUAL de quem acessa:
 *   primavera (céu verde, chuva leve + pétalas, respingos no tênis)
 *   verão     (céu azul, sol forte)
 *   outono    (céu âmbar, folhas ao vento)
 *   inverno   (céu frio, neve caindo)
 * Só essa estação aparece, e o tênis fica PARADO num só nível de desgaste, que
 * acompanha o dia do ano: novo em 1º de janeiro, gasto em 31 de dezembro.
 *
 * Duração: no mínimo MIN_MS (sem piscar), some assim que a primeira lista de
 * provas está na tela (app.js chama window.Loading.done() depois do primeiro
 * render) e nunca passa de MAX_MS — por baixo já há os cards pré-renderizados.
 *
 * Depende de ShoeWear (gallery/shoe-wear.js) e do overlay #loadingScreen.
 * As regras de estação/desgaste ficam em window.LoadingScene (testadas em
 * tests/test_loading_scene.py).
 */
(function () {
  'use strict';

  // ---- pure rules: hemisphere, season, wear (no DOM; unit-tested) -----------
  // Countries wholly or mostly south of the equator (ISO 3166-1 alpha-2).
  var SOUTH_CC = ('AR AU BO BR CL PY PE UY EC NZ ZA NA BW ZW ZM MZ MW MG AO LS SZ '
    + 'MU RE YT KM SC TZ BI RW CD CG GA ID TL PG SB VU FJ TO WS NC PF CK NU TV AS '
    + 'NF FK GS SH').split(' ');
  var SOUTH_TZ = /^(Australia|Antarctica)\/|^America\/(Sao_Paulo|Bahia|Fortaleza|Recife|Belem|Maceio|Araguaina|Manaus|Cuiaba|Campo_Grande|Porto_Velho|Rio_Branco|Noronha|Boa_Vista|Santarem|Eirunepe|La_Paz|Lima|Guayaquil|Santiago|Punta_Arenas|Asuncion|Montevideo|Argentina\/)|^Africa\/(Johannesburg|Maputo|Harare|Lusaka|Windhoek|Luanda|Lubumbashi|Blantyre|Gaborone|Maseru|Mbabane|Kinshasa|Brazzaville|Libreville|Dar_es_Salaam|Bujumbura|Kigali)|^Pacific\/(Auckland|Chatham|Fiji|Tongatapu|Apia|Noumea|Port_Moresby|Tahiti|Pago_Pago|Norfolk|Guadalcanal|Efate|Rarotonga|Niue|Funafuti|Easter|Galapagos)|^Indian\/(Antananarivo|Mauritius|Reunion|Comoro|Mayotte|Mahe)|^Asia\/(Jakarta|Makassar|Jayapura|Dili)|^Atlantic\/(Stanley|South_Georgia|St_Helena)/;
  var NAMED_TZ = /^(Europe|Asia|America|Africa|Atlantic|Pacific|Indian|Arctic)\//;

  // true = southern hemisphere. Order: the location the site already detected
  // ('BR:DF', 'US:' …), else the time zone (DST direction, then the zone name);
  // unknown (UTC, Etc/*, nothing) → southern, the site's home default.
  function isSouthern(o) {
    o = o || {};
    var cc = /^([A-Z]{2}):/.exec(o.geo || '');
    if (cc) return SOUTH_CC.indexOf(cc[1]) >= 0;
    if (typeof o.janOffset === 'number' && typeof o.julOffset === 'number' && o.janOffset !== o.julOffset) {
      return o.janOffset < o.julOffset;           // clocks go forward in January → southern
    }
    var tz = o.tz || '';
    if (SOUTH_TZ.test(tz)) return true;
    if (NAMED_TZ.test(tz)) return false;
    return true;
  }

  var SEASONS = ['spring', 'summer', 'autumn', 'winter'];
  // Meteorological seasons by month, flipped for the southern hemisphere.
  function seasonFor(date, southern) {
    var m = date.getMonth();                       // 0 = Jan
    if (southern) m = (m + 6) % 12;
    if (m === 11 || m <= 1) return 'winter';       // Dec–Feb (north)
    if (m <= 4) return 'spring';                   // Mar–May
    if (m <= 7) return 'summer';                   // Jun–Aug
    return 'autumn';                               // Sep–Nov
  }

  // Shoe wear 0 (new) → 1 (worn) by day of the year: 0 on 1 Jan, 1 on 31 Dec.
  function wearFor(date) {
    var y = date.getFullYear();
    var doy = Math.round((Date.UTC(y, date.getMonth(), date.getDate()) - Date.UTC(y, 0, 1)) / 86400000);
    var last = ((y % 4 === 0 && y % 100 !== 0) || y % 400 === 0) ? 365 : 364;
    return Math.max(0, Math.min(1, doy / last));
  }

  // What the visitor's browser tells us right now (no network: the loader can't
  // wait for the IP lookup, so it uses the location remembered from it).
  function knownGeo() {
    try {
      var s = sessionStorage.getItem('_geoCache');
      if (/^[A-Z]{2}:/.test(s || '')) return s;
    } catch (e) {}
    try {
      var o = JSON.parse(localStorage.getItem('corridas_geo_last') || 'null');
      if (o && /^[A-Z]{2}:/.test(o.v || '')) return o.v;
    } catch (e) {}
    return null;
  }
  function visitorSouthern(date) {
    var o = { geo: knownGeo() };
    try {
      var y = date.getFullYear();
      o.janOffset = new Date(y, 0, 1).getTimezoneOffset();
      o.julOffset = new Date(y, 6, 1).getTimezoneOffset();
      o.tz = Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    } catch (e) {}
    return isSouthern(o);
  }

  window.LoadingScene = { isSouthern: isSouthern, seasonFor: seasonFor, wearFor: wearFor, SEASONS: SEASONS };

  var overlay = document.getElementById('loadingScreen');
  if (!overlay) return;

  if (navigator.webdriver) {                 // automated browsers skip the loader
    if (overlay.parentNode) overlay.parentNode.removeChild(overlay);
    return;
  }

  // No page scroll while the loader is up (wheel, keyboard, touch). Unlocked on
  // every dismiss path; the pre-lock scroll state is irrelevant (fresh page load).
  document.documentElement.classList.add('load-lock');
  function unlock() { document.documentElement.classList.remove('load-lock'); }

  var scene = overlay.querySelector('.load-scene');
  var stage = overlay.querySelector('.load-shoe-stage');
  if (!scene || !stage) { dismissNow(); return; }

  var reduce = false;
  try { reduce = window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch (e) {}

  var ctl = null;
  try { if (window.ShoeWear) ctl = window.ShoeWear.mount(stage); } catch (e) {}
  if (!ctl) { dismissNow(); return; }

  // ---- geometry: shoe centred, fit-to-screen, sole on the ground -----------
  var GROUND_FRAC = 0.62;
  function W() { return stage.offsetWidth; }
  function H() { return stage.offsetHeight; }
  function vw() { return window.innerWidth; }
  function vh() { return window.innerHeight; }
  function groundY() { return vh() * GROUND_FRAC; }
  function setShoe(x, y, s) { stage.style.transform = 'translate(' + x + 'px,' + y + 'px) scale(' + s + ')'; }

  // Ground on the VISIBLE white midsole, not the dark outsole tread: the tread
  // is nearly invisible on the dark dirt, so grounding it left the white sole
  // floating above the ground. With the midsole the sole plainly rests on the
  // dirt (the tread sinks slightly in).
  var soleFrac = 0.88;
  (function () {
    try {
      var sole = stage.querySelector('.midsole') || stage.querySelector('.sole-wrap');
      var sb = stage.getBoundingClientRect();
      if (sole && sb.height) soleFrac = (sole.getBoundingClientRect().bottom - sb.top) / sb.height;
    } catch (e) {}
  })();
  // Leave ~14vh of sky above the shoe so it reads as a shoe standing on a floor
  // (not jammed to the top edge), and keep it within the width.
  function heroScale() { return Math.min(0.82 * vw() / W(), (groundY() - vh() * 0.14) / (soleFrac * H())); }
  function applyHero() {
    var s = heroScale();
    // Sink the sole a few px into the ground so the shoe plainly rests on it.
    setShoe((vw() - W() * s) / 2, groundY() - soleFrac * H() * s + 6, s);
  }

  // ---- the visitor's season and the day's wear, fixed for the whole loader ----
  var today = new Date();
  var SEASON = seasonFor(today, visitorSouthern(today));

  // ---- build the weather layers (no markup change in the shells) -----------
  function rnd(a, b) { return a + Math.random() * (b - a); }
  function layer(cls) { var d = document.createElement('div'); d.className = cls; scene.appendChild(d); return d; }
  function field(cls, n, gen) {
    var c = layer(cls);
    if (reduce) return c;
    var h = ''; for (var i = 0; i < n; i++) h += gen(i); c.innerHTML = h; return c;
  }

  // Sky washes, one per season; only the current one is shown (.s-<season>).
  var sky = layer('load-sky');
  sky.innerHTML = '<div class="sky-spring"></div><div class="sky-summer"></div>'
                + '<div class="sky-autumn"></div><div class="sky-winter"></div>';

  // Spring: light slanted rain + drifting blossom petals.
  if (SEASON === 'spring') field('load-rain', Math.max(28, Math.min(70, Math.round(vw() / 22))), function () {
    return '<span class="load-drop" style="left:' + rnd(0, 100).toFixed(2) + '%;height:' + rnd(6, 13).toFixed(1)
      + 'vh;animation-duration:' + rnd(0.55, 1.0).toFixed(2) + 's;animation-delay:' + (-rnd(0, 1.2)).toFixed(2)
      + 's;opacity:' + rnd(0.3, 0.65).toFixed(2) + '"></span>';
  });
  var PETALS = ['#f3b6cf', '#f7c9d8', '#eaa6c6', '#f4a9c4'];
  if (SEASON === 'spring') field('load-petals', 28, function (i) {
    return '<span class="load-petal" style="left:' + rnd(-4, 100).toFixed(2) + '%;--c:' + PETALS[i % PETALS.length]
      + ';width:' + rnd(11, 19).toFixed(0) + 'px;animation-duration:' + rnd(3.0, 5.0).toFixed(2)
      + 's;animation-delay:' + (-rnd(0, 4)).toFixed(2) + 's"></span>';
  });
  var splashes = layer('load-splashes');   // rain hitting the ground + the shoe (spring)

  // Summer: the sun.
  layer('load-sun');

  // Autumn: leaves blown across by the wind (only built in autumn).
  var LEAF = '<svg viewBox="0 0 24 24" xmlns="http://www.w3.org/2000/svg">'
    + '<path d="M12 1 C19 6 21 15 12 23 C3 15 5 6 12 1 Z" fill="currentColor"/>'
    + '<path d="M12 3 L12 21" stroke="rgba(0,0,0,.28)" stroke-width="1" fill="none"/>'
    + '<path d="M12 9 L8 7 M12 9 L16 7 M12 13 L8 11 M12 13 L16 11" stroke="rgba(0,0,0,.18)" stroke-width="0.8" fill="none"/></svg>';
  var LCOL = ['#c0612a', '#d98b3a', '#8a9a3b', '#b5482a', '#caa24a', '#9c5a25'];
  if (SEASON === 'autumn') field('load-leaves', 14, function (i) {
    return '<span class="load-leaf" style="--y0:' + rnd(4, 50).toFixed(1) + 'vh;color:' + LCOL[i % LCOL.length]
      + ';width:' + rnd(13, 28).toFixed(0) + 'px;animation-duration:' + rnd(2.2, 4.0).toFixed(2)
      + 's;animation-delay:' + (-rnd(0, 4)).toFixed(2) + 's">' + LEAF + '</span>';
  });

  // Winter: snow.
  if (SEASON === 'winter') field('load-snow', Math.max(34, Math.min(80, Math.round(vw() / 18))), function () {
    var sz = rnd(3, 7).toFixed(1);
    return '<span class="load-flake" style="left:' + rnd(0, 100).toFixed(2) + '%;width:' + sz + 'px;height:' + sz
      + 'px;animation-duration:' + rnd(2.6, 5.0).toFixed(2) + 's;animation-delay:' + (-rnd(0, 5)).toFixed(2)
      + 's;opacity:' + rnd(0.55, 1).toFixed(2) + '"></span>';
  });
  layer('load-frost');   // snow settled on the ground (winter only)

  // ---- run: one season, one fixed wear level, short ----------------------
  function now() { return (window.performance && performance.now) ? performance.now() : Date.now(); }

  var MIN_MS = 600;      // long enough not to flash
  var MAX_MS = 2500;     // never longer than this (prerendered cards sit underneath)
  var startT = now(), done = false, finished = false, raf = null, lastSplash = 0;

  function spawnSplash() {
    var shoe = stage.getBoundingClientRect(), onShoe = Math.random() < 0.5, s = document.createElement('span');
    if (onShoe) {
      s.className = 'load-spat';
      s.style.left = (shoe.left + shoe.width * rnd(0.22, 0.78)) + 'px';
      s.style.top = (shoe.top + shoe.height * rnd(0.12, 0.52)) + 'px';
    } else {
      s.className = 'load-ripple';
      var w = rnd(10, 32);
      s.style.left = (Math.random() * vw()) + 'px';
      s.style.top = (groundY() + rnd(0, 8)) + 'px';
      s.style.width = w + 'px'; s.style.height = (w * 0.4) + 'px';
    }
    splashes.appendChild(s);
    s.addEventListener('animationend', function () { if (s.parentNode) s.parentNode.removeChild(s); });
  }

  ctl.setProgress(wearFor(today));   // fixed for the whole loader
  applyHero();
  overlay.classList.add('s-' + SEASON);

  function tick() {
    var t = now() - startT;
    if (!reduce && SEASON === 'spring' && t - lastSplash >= 90) { lastSplash = t; spawnSplash(); spawnSplash(); }
    if ((done && t >= MIN_MS) || t >= MAX_MS) { finish(); return; }
    raf = requestAnimationFrame(tick);
  }
  raf = requestAnimationFrame(tick);

  function finish() {
    if (finished) return;
    finished = true;
    if (raf) cancelAnimationFrame(raf);
    unlock();                        // scroll back as soon as the fade-out starts
    overlay.classList.add('hidden');
    setTimeout(dismissNow, 350);
  }

  function dismissNow() {
    unlock();
    if (overlay && overlay.parentNode) overlay.parentNode.removeChild(overlay);
  }

  window.addEventListener('resize', function () { if (!finished) applyHero(); });
  window.Loading = { done: function () { done = true; } };
  setTimeout(finish, MAX_MS + 500);   // safety net if rAF is throttled (background tab)
  setTimeout(unlock, 8500);   // mirrors the CSS loadFailsafe: never trap scroll
})();
