// Обычный скрипт применяет тему до первой отрисовки и сообщает, если браузер не поддерживает модули.
(function () {
  var tested = /^\/tested(\/|$)/.test(location.pathname);
  var prefix = tested ? 'wct:' : 'wc:';
  // Отдельное название отличает ярлык tested от основного на домашнем экране.
  if (tested) {
    var manifest = document.querySelector('link[rel="manifest"]');
    if (manifest) manifest.setAttribute('href', 'manifest-tested.json');
    var title = document.querySelector('meta[name="apple-mobile-web-app-title"]');
    if (title) title.setAttribute('content', 'Когда пара? tested');
    document.title = 'Когда пара? tested';
  }
  try {
    var theme = JSON.parse(localStorage.getItem(prefix + 'theme') || 'null');
    if (theme === 'dark' || theme === 'light') document.documentElement.setAttribute('data-theme', theme);
    // До загрузки site.js проверяем срок «Vice» по времени колледжа. Активная тема отключает «Стекло».
    var glass = JSON.parse(localStorage.getItem(prefix + 'glass') || 'false') === true;
    var vice = JSON.parse(localStorage.getItem(prefix + 'vice') || 'false') === true &&
      Date.now() < Date.parse('2027-01-01T00:00:00+07:00');
    if (vice) document.documentElement.setAttribute('data-vice', '');
    else if (glass) document.documentElement.setAttribute('data-glass', '');
  } catch (e) { /* хранилище запрещено — тема системная */ }

  var OLD = 'Браузер слишком старый для этого сайта. Обновите его или откройте сайт ' +
    'в Chrome, Safari, Firefox или Яндекс Браузере.';

  function say(text) {
    var app = document.getElementById('app');
    if (!app) return;
    app.innerHTML = '';
    var p = document.createElement('p');
    p.className = 'boot';
    p.appendChild(document.createTextNode(text));
    app.appendChild(p);
  }

  var modules = 'noModule' in document.createElement('script');
  document.addEventListener('DOMContentLoaded', function () {
    if (!modules) {
      say(OLD);
      return;
    }
    // Даже при поддержке модулей возможна ошибка загрузки или разбора скрипта.
    setTimeout(function () {
      if (!window.__whensclassStarted) {
        say('Страница не загрузилась. Обновите её; не поможет — возможно, браузер слишком ' +
          'старый: откройте сайт в Chrome, Safari, Firefox или Яндекс Браузере.');
      }
    }, 15000);
  });
})();
