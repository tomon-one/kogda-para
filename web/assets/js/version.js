// Версия сайта меняется при видимых пользователю изменениях.
// Скрипт публикации отдельно подставляет номер сборки для раздела «О сайте».
export var VERSION = 'веб-0.2.16';

// publish_web.sh подставляет в скрипты и HTML один номер сборки для проверки в mixedBuild.
var SCRIPT_BUILD = '__BUILD__';

export function build() {
  var meta = document.querySelector('meta[name="build"]');
  var value = meta ? meta.getAttribute('content') : '';
  // Разделение маркера защищает сравнение от подстановки номера сборки при публикации.
  return value && value !== '__' + 'BUILD__' ? value : 'разработка';
}

/**
 * При смене воркера во время загрузки версии HTML и скриптов могут разойтись.
 * В этом случае возвращается номер сборки скриптов, иначе null.
 */
export function mixedBuild() {
  var page = build();
  if (page === 'разработка' || SCRIPT_BUILD.indexOf('__') === 0) return null;
  return page !== SCRIPT_BUILD ? SCRIPT_BUILD : null;
}
