import { h, clear, spinner, searchField, loadFailed, registerSectionView } from './dom.js';
import { onlineLink } from './days.js';
import { capitalize, dayRange } from '../time.js';

export function examsView(app) {
  var data = app.state.exams;
  if (data === 'failed') {
    return loadFailed('График экзаменов не загрузился.', function () { app.loadExams(true); });
  }
  app.loadExams(false);
  if (!data) return spinner();
  if (!data.rows.length) return h('div', { class: 'explanation' }, h('h2', null, 'Графика пока нет'),
    h('p', null, 'Действующего графика экзаменов в таблице колледжа нет.'));
  var own = app.chosen();
  var key = 'exams:' + (own ? own.id : '');
  if (app.state.queries[key] === undefined) app.state.queries[key] = own ? own.name : '';
  var results = h('div', { class: 'results exam-days' });
  function fill() {
    var q = app.state.queries[key].trim().toLowerCase();
    clear(results);
    data.rows.forEach(function (row) {
      var matchesGroup = row.group.toLowerCase().indexOf(q) >= 0;
      var events = matchesGroup ? row.events : row.events.filter(function (event) {
        var mine = own && q === own.name.toLowerCase() && (event.audience || []).indexOf((app.isTeacher() ? 'teacher:' : 'group:') + own.id) >= 0;
        return mine || [event.title].concat(event.details).some(function (line) { return line.toLowerCase().indexOf(q) >= 0; });
      });
      if (!events.length) return;
      results.appendChild(h('section', { class: 'list-card exam-card' },
        h('h3', { class: 'exam-date' }, dayRange(row.date, row.date)),
        row.group.toLowerCase() === q ? null : h('div', { class: 'exam-group' }, row.group),
        events.map(function (event) {
          var links = event.links || [];
          function caption(line) {
            return links.reduce(function (text, url) { return text.split(url).join(''); }, line).trim();
          }
          return h('div', { class: 'exam-event' },
            h('span', { class: 'exam-time' }, event.time || '—'),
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
