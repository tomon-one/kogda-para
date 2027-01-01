// Ключ общий для рабочих процессов nginx и исчезает после полного перезапуска.
import hash from 'crypto';

const ttl = 1800;
const name = '__Host-wc-session';
const windowMs = 300000;
const wideLimit = 120;
const distinctShare = 0.8;

function signature(payload) {
    const keys = ngx.shared.whensclass_keys;
    let key = keys.get('hmac');
    if (!key) {
        const bytes = crypto.getRandomValues(new Uint8Array(32));
        keys.add('hmac', Buffer.from(bytes).toString('hex'));
        key = keys.get('hmac');
    }
    return hash.createHmac('sha256', Buffer.from(key, 'hex')).update(payload).digest('hex');
}

function sessionId(r) {
    const header = r.headersIn.Cookie;
    if (!header) return '';
    const cookie = header.split(';')
        .map(part => part.trim()).find(part => part.startsWith(name + '='));
    if (!cookie) return '';
    return validatedId(cookie.slice(name.length + 1), '');
}

function validatedId(token, scope) {
    const match = /^(\d{10})\.([0-9a-f]{32})\.([0-9a-f]{64})$/.exec(token);
    if (!match) return '';
    const remaining = Number(match[1]) - Math.floor(Date.now() / 1000);
    if (remaining <= 0 || remaining > ttl) return '';
    const expected = signature(scope + match[1] + '.' + match[2]);
    let difference = 0;
    for (let i = 0; i < expected.length; i++) {
        difference |= expected.charCodeAt(i) ^ match[3].charCodeAt(i);
    }
    return difference === 0 ? match[2] : '';
}

// Одно расписание может прийти несколькими страницами, через home или по старому адресу.
function schedule(r) {
    const match = /^\/v[12]\/(home|schedule|teacher|day-image)\/([^/]+)(?:\/([0-9-]+\.png))?$/.exec(r.uri);
    if (!match) return;
    const android = r.variables.whensclass_android_session;
    const browser = r.variables.whensclass_session;
    const image = match[1] === 'day-image';
    const teacher = match[1] === 'teacher' || (match[1] === 'home' && r.args.kind === 'teacher');
    const item = image ? 'png:' + match[2] + '/' + match[3] : (teacher ? 't:' : 'g:') + match[2];
    const kind = android ? 'android' : browser ? 'web' : 'guest';
    // Один IP может объединять много гостей, поэтому его счётчика недостаточно для блокировки.
    const limit = android ? 48 : browser ? 24 : 96;
    const now = Date.now();
    const bucket = Math.floor(now / windowMs);
    const client = ':' + kind + ':' + (android || browser || r.remoteAddress);
    return {kind, limit, client, bucket, item, cost: image ? 4 : 1, keep: (bucket + 2) * windowMs - now};
}

function counter(read, client, limit) {
    const owner = signature(read.bucket + client);
    return {client, limit, owner, bucket: read.bucket, item: read.item};
}

function itemKey(group) {
    return signature(group.owner + ':' + group.item);
}

// Смена cookie не меняет соединение. У соседнего телефона за тем же NAT свой счётчик.
function connection(r, read) {
    const id = r.variables.connection;
    if (read.kind !== 'android' && id) return counter(read, ':connection:' + id, 96);
}

function bulk(group, score, total) {
    if (!(score > group.limit)) return false;
    const counts = ngx.shared.whensclass_reads;
    if (total === undefined) total = counts.get(group.owner + ':total');
    if (!(score >= total * distinctShare)) return false;
    const previous = signature((group.bucket - 1) + group.client);
    const before = counts.get(previous);
    return before > group.limit && before >= counts.get(previous + ':total') * distinctShare;
}

function quota(group) {
    if (!group) return '';
    const counts = ngx.shared.whensclass_reads;
    const owner = group.owner;
    // Для массовой выборки лимит действует и при смене пятиминутного интервала.
    const key = 'wide' + group.client;
    const wide = counts.get(key) > Date.now();
    if (!wide && !bulk(group, counts.get(owner))) return '';
    if (counts.has(itemKey(group))) return '';
    return wide ? key : owner;
}

function known(group) {
    const counts = ngx.shared.whensclass_reads;
    return group && (counts.has(group.owner) || counts.has(signature((group.bucket - 1) + group.client)));
}

// За общим Wi-Fi одинаковые запросы могут прийти от разных пользователей.
// Серия учитывается после выдачи расписания и не влияет на решение по текущему запросу.
function repeatedFirst(r, read) {
    const counts = ngx.shared.whensclass_reads;
    const network = counter(read, ':first:' + r.remoteAddress, 96);
    const last = counts.get(network.owner + ':last');
    // В числовом словаре нужен только короткий отпечаток последнего элемента.
    const tag = parseInt(signature(network.client + ':' + read.item).slice(0, 12), 16);
    counts.set(network.owner + ':last', tag);
    let streak = 0;
    if (last !== undefined) {
        const pair = network.client + ':' + last + ':' + tag;
        if (counts.has(signature((read.bucket - 1) + pair))) {
            streak = (counts.get(network.owner + ':run') || 0) + 1;
        }
        counts.add(signature(read.bucket + pair), 1, read.keep);
    }
    counts.set(network.owner + ':run', streak);
    return record(read, network, false) === '-bulk' && streak >= 6;
}

function bulkKey(r) {
    if (r.method !== 'GET') return '';
    try {
        const read = schedule(r);
        if (!read) return '';
        const personal = read.kind !== 'guest' && counter(read, read.client, read.limit);
        const channel = connection(r, read);
        if (channel && read.cost === 1 && !known(channel) && !known(personal)) {
            r.variables.whensclass_first = '1';
            return '';
        }
        return quota(personal) || quota(channel);
    } catch (e) {
        r.variables.whensclass_observation = 'unavailable';
    }
    return '';
}

function record(read, group, individual) {
    const counts = ngx.shared.whensclass_reads;
    const fresh = counts.add(itemKey(group), 1);
    // До конца следующего окна нужны только суммы. На общем Wi-Fi много повторов одних и тех же групп.
    const total = counts.incr(group.owner + ':total', read.cost, 0, read.keep);
    if (!fresh) return '-repeat';
    const score = counts.incr(group.owner, read.cost, 0, read.keep);
    // Только сессия или соединение. Повторы, ошибки и общий IP не продлевают ограничение.
    if (individual && score >= total * distinctShare) {
        const key = 'wide' + group.client;
        const now = Date.now();
        if (score >= wideLimit || counts.get(key) > now) {
            counts.set(key, now + windowMs, windowMs);
            return '-bulk';
        }
    }
    return bulk(group, score, total) ? '-bulk' : score > group.limit ? '-over' : '-new';
}

function observe(r) {
    const read = schedule(r);
    if (!read) return;
    const label = record(read, counter(read, read.client, read.limit), read.kind !== 'guest');
    const channel = connection(r, read);
    const repeated = channel && record(read, channel, true) === '-bulk';
    if (r.variables.whensclass_first && repeatedFirst(r, read)) {
        r.variables.whensclass_observation = 'first-bulk';
    } else {
        r.variables.whensclass_observation = repeated && label !== '-bulk' ? 'connection-bulk' : read.kind + label;
    }
}

// За общим адресом могут быть тысячи браузеров. Частота выдачи нужна только для наблюдения.
function issuance(r) {
    const now = Date.now();
    const bucket = Math.floor(now / windowMs);
    const client = ':issued:' + r.remoteAddress;
    const counts = ngx.shared.whensclass_reads;
    const count = counts.incr(signature(bucket + client), 1, 0, (bucket + 2) * windowMs - now);
    if (count <= 96) return 'issued';
    return counts.get(signature((bucket - 1) + client)) > 96 ? 'issued-again' : 'issued-peak';
}

function busyIp(r) {
    const key = signature(':busy:' + r.remoteAddress);
    return ngx.shared.whensclass_reads.has(key) ? r.remoteAddress : '';
}

function respond(r) {
    // Кэш должен различать вызов страницы расписания и вызов с другого сайта.
    const vary = r.headersOut.Vary;
    if (vary !== '*') r.headersOut.Vary = vary ? vary + ', Sec-Fetch-Site' : 'Sec-Fetch-Site';
    if (r.status === 403 || r.status === 429) {
        r.headersOut['Cache-Control'] = 'no-store';
        return;
    }
    if ((r.status !== 200 && r.status !== 304) || r.method !== 'GET') return;
    const android = r.variables.whensclass_android_session;
    const browser = r.variables.whensclass_session;
    try {
        if (r.variables.limit_req_status === 'DELAYED') {
            ngx.shared.whensclass_reads.set(signature(':busy:' + r.remoteAddress), 1, 2000);
        }
        if (r.status === 200) observe(r);
    } catch (e) {
        // Ошибка сбора статистики не должна прерывать выдачу расписания.
        r.variables.whensclass_observation = 'unavailable';
    }
    const site = r.headersIn['Sec-Fetch-Site'];
    const fromSite = site === 'same-site' && r.variables.host === 'api.kogda-para-nsk.ru' &&
        r.headersIn.Origin === 'https://kogda-para-nsk.ru';
    if ((site !== 'same-origin' && !fromSite) || browser || android) return;
    const payload = (Math.floor(Date.now() / 1000) + ttl) + '.' + r.variables.request_id;
    r.headersOut['Set-Cookie'] = name + '=' + payload + '.' + signature(payload) +
        '; Path=/; Max-Age=' + ttl + '; Secure; HttpOnly; SameSite=Strict';
    // Общий кэш не должен передать идентификатор следующему браузеру.
    r.headersOut['Cache-Control'] = 'private, no-store';
    try {
        r.variables.whensclass_issued = issuance(r);
    } catch (e) {
        r.variables.whensclass_issued = 'unavailable';
    }
}

const publicKey = /^[A-Za-z0-9+/]{122}==$/;

async function verifiedAndroid(r) {
    if (r.method !== 'GET' || !r.uri.startsWith('/v2/')) return '';
    const token = r.headersIn['X-WhensClass-Quota'];
    const proof = /^(\d{10})\.([0-9a-f]{32})\.([A-Za-z0-9+/]{86}==)$/.exec(r.headersIn['X-WhensClass-Proof']);
    if (!token || !proof || Math.abs(Date.now() / 1000 - Number(proof[1])) > 30) return '';
    const split = token.lastIndexOf('.');
    const spki = token.slice(split + 1);
    if (!publicKey.test(spki)) return '';
    const host = r.variables.host;
    const id = validatedId(token.slice(0, split), 'android:' + host + ':' + spki + ':');
    if (!id) return '';
    const key = await crypto.subtle.importKey('spki', Buffer.from(spki, 'base64'),
        {name:'ECDSA', namedCurve:'P-256'}, false, ['verify']);
    const data = ['GET', 'https://' + host + r.variables.request_uri, token, proof[1], proof[2]].join('\n');
    const valid = await crypto.subtle.verify({name:'ECDSA', hash:'SHA-256'}, key,
        Buffer.from(proof[3], 'base64'), Buffer.from(data));
    // У всех процессов nginx одна отметка. Только один из одновременных запросов получит квоту.
    return valid && ngx.shared.whensclass_proofs.add(id + ':' + proof[2], '1') ? id : '';
}

async function androidId(r) {
    let id = '';
    try {
        id = await verifiedAndroid(r);
    } catch (e) {
        // Если проверка недоступна, остаётся гостевой доступ.
    }
    r.setReturnValue(id);
}

function issueAndroid(r) {
    const spki = r.headersOut['X-WhensClass-Verified'];
    delete r.headersOut['X-WhensClass-Verified'];
    r.headersOut['Cache-Control'] = 'no-store';
    if (r.status === 204 && publicKey.test(spki)) {
        const payload = (Math.floor(Date.now() / 1000) + ttl) + '.' + r.variables.request_id;
        const mac = signature('android:' + r.variables.host + ':' + spki + ':' + payload);
        r.headersOut['X-WhensClass-Quota'] = payload + '.' + mac + '.' + spki;
    }
}

export default { sessionId, respond, androidId, issueAndroid, bulkKey, busyIp };
