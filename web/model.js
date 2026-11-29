// Nama dan keterangan perangkat dari apa yang bisa dibaca peramban.
//
// Batasnya: Safari tidak pernah menyebut model iPhone, hanya "iPhone". Yang tersedia ukuran layar, dan beberapa model
// berukuran sama (iPhone 12 dan 12 Pro keduanya 390×844), jadi hasilnya daftar KEMUNGKINAN, bukan satu nama. Model
// Android dibaca dari Client Hints (Chrome) atau dari UA lama; pada HP lain hanya kategori yang diketahui. Nama yang
// diketik pemilik di Setelan tidak pernah ditimpa tebakan ini (server memakai nama ini hanya saat perangkat pertama
// kali mendaftar).

const IPHONE = {                               // "lebar×tinggi@dpr" (CSS px, potret) -> kemungkinan model
  '320x568@2': 'iPhone 5 / 5s / 5c / SE (2016)',
  '375x667@2': 'iPhone 6 / 6s / 7 / 8 / SE (2020) / SE (2022)',
  '414x736@3': 'iPhone 6 Plus / 6s Plus / 7 Plus / 8 Plus',
  '375x812@3': 'iPhone X / XS / 11 Pro / 12 mini / 13 mini',
  '414x896@2': 'iPhone XR / 11',
  '414x896@3': 'iPhone XS Max / 11 Pro Max',
  '390x844@3': 'iPhone 12 / 12 Pro / 13 / 13 Pro / 14 / 16e',
  '428x926@3': 'iPhone 12 Pro Max / 13 Pro Max / 14 Plus',
  '393x852@3': 'iPhone 14 Pro / 15 / 15 Pro / 16 / 17',
  '430x932@3': 'iPhone 14 Pro Max / 15 Plus / 15 Pro Max / 16 Plus',
  '402x874@3': 'iPhone 16 Pro / 17 Pro',
  '440x956@3': 'iPhone 16 Pro Max / 17 Pro Max',
};

const ANDROID_BRANDS = [                       // awalan nomor model yang pasti milik satu merek
  [/^(SM|SCH|SGH|GT)-/i, 'Samsung'],
  [/^CPH\d/i, 'OPPO'],
  [/^RMX\d/i, 'realme'],
  [/^XT\d/i, 'Motorola'],
  [/^LM-/i, 'LG'],
  [/^Pixel\b/i, 'Google'],
];

const MAX_NAME = 40;                           // sama dengan batas server; lebih panjang ditolak dan jadi "Perangkat"

const clean = (s, max) => String(s || '').replace(/[^\p{L}\p{N} ._+()/-]/gu, '').replace(/\s+/g, ' ').trim().slice(0, max);

function browserOf(ua) {
  if (/EdgA|EdgiOS|Edg\//.test(ua)) return 'Edge';
  if (/OPR\/|OPiOS|Opera/.test(ua)) return 'Opera';
  if (/SamsungBrowser/.test(ua)) return 'Samsung Internet';
  if (/FxiOS|Firefox/.test(ua)) return 'Firefox';
  if (/CriOS|Chrome|Chromium/.test(ua)) return 'Chrome';
  if (/Safari/.test(ua)) return 'Safari';
  return '';
}

function androidModel(env) {
  let m = clean(env.model, 30);
  if (!m) {                                     // UA lama: "Android 13; SM-A546E Build/..." (UA Chrome terbaru hanya "K")
    const hit = /Android [\d.]+; ([^;)]+?)(?: Build\/[^;)]*)?[;)]/.exec(env.ua || '');
    m = hit ? clean(hit[1], 30) : '';
  }
  if (!m || /^(K|Mobile|Tablet|Android)$/i.test(m)) return '';
  for (const [re, brand] of ANDROID_BRANDS) if (re.test(m)) return `${brand} ${m}`;
  return m.includes(' ') ? m : `Android ${m}`;   // "Redmi Note 11" sudah nama; "M2101K6G" masih kode
}

/** {name, detail} dari lingkungan peramban `env` = {ua, touch, w, h, dpr, model}. Murni: tanpa akses ke window. */
export function describeDevice(env) {
  const ua = env.ua || '';
  const small = Math.min(env.w || 0, env.h || 0), big = Math.max(env.w || 0, env.h || 0);
  let name = 'Perangkat', guess = '', phone = false;
  if (/iPhone/.test(ua)) {
    name = 'iPhone'; phone = true;
    const list = IPHONE[`${small}x${big}@${Math.round(env.dpr || 0)}`];
    if (list) guess = `Kemungkinan ${list}`;
  } else if (/iPad/.test(ua) || (/Macintosh/.test(ua) && (env.touch || 0) > 1)) {
    name = 'iPad'; phone = true;                // iPadOS meminta situs desktop dan mengaku Mac; layar sentuh membongkarnya
  } else if (/Android/.test(ua)) {
    phone = true;
    name = androidModel(env) || (/Mobile/.test(ua) ? 'Ponsel Android' : 'Tablet Android');
  } else if (/CrOS/.test(ua)) name = 'Chromebook';
  else if (/Windows/.test(ua)) name = 'Laptop Windows';
  else if (/Macintosh|Mac OS X/.test(ua)) name = 'Mac';
  else if (/Linux|X11/.test(ua)) name = 'Laptop Linux';

  const screen = small && big ? (phone ? `${small}×${big}` : `${env.w}×${env.h}`) : '';
  const detail = [guess, browserOf(ua), screen && `layar ${screen}`].filter(Boolean).join(' · ');   // paling panjang sekitar 85 karakter
  return { name: clean(name, MAX_NAME) || 'Perangkat', detail };
}

/** Baca lingkungan peramban ini. Client Hints (model Android) hanya ada di konteks aman dan dibatasi waktunya. */
export async function readEnv() {
  const scr = window.screen || {};
  const env = {
    ua: navigator.userAgent || '', touch: navigator.maxTouchPoints || 0,
    w: scr.width || window.innerWidth, h: scr.height || window.innerHeight, dpr: window.devicePixelRatio || 1, model: '',
  };
  const hints = navigator.userAgentData;
  if (hints && typeof hints.getHighEntropyValues === 'function') {
    try {
      const got = await Promise.race([hints.getHighEntropyValues(['model']), new Promise((r) => setTimeout(() => r(null), 800))]);
      if (got && typeof got.model === 'string') env.model = got.model;
    } catch { /* tidak tersedia: cukup dari UA */ }
  }
  return env;
}

let cached = null;
/** Nama dan keterangan perangkat ini, dihitung sekali per halaman. Tidak pernah gagal: paling buruk "Perangkat". */
export function identity() {
  cached ||= readEnv().then(describeDevice).catch(() => ({ name: 'Perangkat', detail: '' }));
  return cached;
}
