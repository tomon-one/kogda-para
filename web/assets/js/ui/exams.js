import { h, clear, spinner, searchField, loadFailed, registerSectionView } from './dom.js';
import { onlineLink } from './days.js';
import { assessmentTime, capitalize, dayRange } from '../time.js';

export function examsView(app) {
  var data = app.state.exams;
  if (data === 'failed') {
    return loadFailed('График экзаменов не загрузился.', function () { app.loadExams(true); });
  }
  if (!data) return spinner();
  if (!data.rows.length) return h('div', { class: 'explanation' }, h('h2', null, 'Графика пока нет'),
    h('p', null, 'Действующего графика экзаменов в таблице колледжа нет.'));
  var own = app.chosen();
  var audience = own ? (app.isTeacher() ? 'teacher:' : 'group:') + own.id : '';
  var key = 'exams:' + audience;
  if (app.state.queries[key] === undefined) app.state.queries[key] = own ? own.name : '';
  var results = h('div', { class: 'results exam-days' });
  function fill() {
    var q = app.state.queries[key].trim().toLowerCase();
    var mine = own && q === own.name.toLowerCase();
    function matches(text) { return text.toLowerCase().indexOf(q) >= 0; }
    clear(results);
    data.rows.forEach(function (row) {
      var group = row.group.toLowerCase();
      var events = group.indexOf(q) >= 0 ? row.events : row.events.filter(function (event) {
        return (mine && event.audience && event.audience.indexOf(audience) >= 0) ||
          matches(event.title) || event.details.some(matches);
      });
      if (!events.length) return;
      results.appendChild(h('section', { class: 'list-card exam-card' },
        h('h3', { class: 'exam-date' }, dayRange(row.date, row.date)),
        group === q ? null : h('div', { class: 'exam-group' }, row.group),
        events.map(function (event) {
          var links = event.links || [];
          function caption(line) {
            return links.reduce(function (text, url) { return text.split(url).join(''); }, line || '').trim();
          }
          return h('div', { class: 'exam-event' },
            h('span', { class: 'exam-time' }, assessmentTime(event.time) || 'Время не указано'),
            h('div', null, h('strong', null, capitalize(caption(event.title))),
              event.details.concat(event.place).map(caption).filter(Boolean).map(function (line) {
                return h('div', { class: 'exam-detail' }, line);
              }), links.map(function (url, i) {
                return onlineLink(url, [row.date, row.group, event.time, event.title, i].join('/'));
              })));
        })));
    });
    if (!results.firstChild) results.appendChild(h('p', { class: 'muted' }, 'По этому запросу записей нет. Измените или очистите поиск.'));
  }
  var input = searchField(app, key, 'Группа, преподаватель или предмет', fill);
  fill();
  return h('div', { class: 'retakes' }, h('div', { class: 'search-wrap' }, input), results);
}

registerSectionView('exams', examsView);
