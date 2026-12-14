// Ключ общий для рабочих процессов nginx и исчезает после полного перезапуска.
import hash from 'crypto';

const ttl = 1800;
const name = '__Host-wc-session';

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
    const cookie = (r.headersIn.Cookie || '').split(';')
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

function respond(r) {
    // Кэш должен различать вызов страницы расписания и вызов с другого сайта.
    const vary = r.headersOut.Vary;
    if (vary !== '*') r.headersOut.Vary = vary ? vary + ', Sec-Fetch-Site' : 'Sec-Fetch-Site';
    if (r.status === 403 || r.status === 429) {
        r.headersOut['Cache-Control'] = 'no-store';
        return;
    }
    if ((r.status !== 200 && r.status !== 304) || r.method !== 'GET' ||
        r.headersIn['Sec-Fetch-Site'] !== 'same-origin' || r.variables.whensclass_session) return;
    const payload = (Math.floor(Date.now() / 1000) + ttl) + '.' + r.variables.request_id;
    r.headersOut['Set-Cookie'] = name + '=' + payload + '.' + signature(payload) +
        '; Path=/; Max-Age=' + ttl + '; Secure; HttpOnly; SameSite=Strict';
    // Общий кэш не должен передать идентификатор следующему браузеру.
    r.headersOut['Cache-Control'] = 'private, no-store';
}

function androidId(r) {
    return validatedId(r.headersIn['X-WhensClass-Quota'] || '', 'android:');
}

function issueAndroid(r) {
    const verified = r.status === 204 && r.headersOut['X-WhensClass-Verified'] === '1';
    delete r.headersOut['X-WhensClass-Verified'];
    r.headersOut['Cache-Control'] = 'no-store';
    if (verified) {
        const payload = (Math.floor(Date.now() / 1000) + ttl) + '.' + r.variables.request_id;
        r.headersOut['X-WhensClass-Quota'] = payload + '.' + signature('android:' + payload);
    }
}

export default { sessionId, respond, androidId, issueAndroid };
