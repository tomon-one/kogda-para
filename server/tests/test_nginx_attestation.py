"""Проверка пропуска с тестовым ключом через nginx, njs и Rust."""
import base64
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

import pytest
import test_nginx_api as nginx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils

edge = nginx.edge
native_server = nginx.native_server


def signed(key, host, path, ticket, offset=0):
    stamp = str(int(time.time()) + offset)
    nonce = uuid.uuid4().hex
    data = "\n".join(["GET", f"https://{host}{path}", ticket, stamp, nonce]).encode()
    der = key.sign(data, ec.ECDSA(hashes.SHA256()))
    raw = b"".join(n.to_bytes(32, "big") for n in utils.decode_dss_signature(der))
    proof = f"{stamp}.{nonce}.{base64.b64encode(raw).decode()}"
    return {"X-WhensClass-Quota": ticket, "X-WhensClass-Proof": proof}


def test_attestation_disabled_without_configuration(edge):
    assert edge.post("/v2/attestation/challenge").status_code == 404
    assert edge.post("/v2/attestation/complete", json={}).status_code == 404


def encoded_key(key):
    public = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(public).decode()


def install_verifier(tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    verifier = tmp_path / "verifier"
    verifier.write_text('#!/bin/sh\n[ "$1" = "--worker" ] || exit 1\n'
                        'while read -r package nonce fields; do\n'
                        '  [ "$package" = "ru.whensclass.tested" ] || exit 1\n'
                        '  echo "$nonce $fields" > "$0.input"\n'
                        f'  echo "$nonce {encoded_key(key)}"\ndone\n')
    verifier.chmod(0o700)
    return key


@pytest.mark.parametrize("native_server", [True], indirect=True)
def test_challenge_burst_leaves_room_for_completion(edge, native_server, tmp_path):
    install_verifier(tmp_path)
    start = "/v2/attestation/challenge"
    main = {"Host": "kogda-para-nsk.ru"}
    issued = edge.post(start, headers=nginx.API).json()
    for host in (main, nginx.API):
        assert edge.post(start, headers=host).status_code == 200
    # Без отдельного лимита этот всплеск исчерпывает и квоту на complete.
    for host in (main, nginx.API) * 5:
        assert edge.post(start, headers=host).status_code == 429

    payload = {"package": "ru.whensclass.tested", "challenge": issued["challenge"],
               "signature": "AA==", "chain": ["AA==", "AA=="]}
    result = edge.post("/v2/attestation/complete", headers=nginx.API, json=payload)
    assert result.status_code == 204 and result.headers["X-WhensClass-Quota"]
    assert edge.get("/v2/home/a", headers=nginx.API).status_code == 200


@pytest.mark.parametrize("native_server", [True], indirect=True)
def test_two_attestations_share_one_worker(edge, native_server, tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    verifier = tmp_path / "verifier"
    verifier.write_text('#!/bin/sh\nset -eu\necho $$ >> "$0.starts"\n'
                        'while read -r package nonce fields; do\nmkdir "$0.busy"\n'
                        'while [ ! -f "$0.release" ]; do sleep 0.02; done\nrmdir "$0.busy"\n'
                        f'echo "$nonce {encoded_key(key)}"\ndone\n')
    verifier.chmod(0o700)

    def complete(challenge):
        payload = {"package": "ru.whensclass.tested", "challenge": challenge,
                   "signature": "AA==", "chain": ["AA==", "AA=="]}
        return edge.post("/v2/attestation/complete", json=payload).status_code

    challenges = [edge.post("/v2/attestation/challenge").json()["challenge"] for _ in range(3)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(complete, challenge) for challenge in challenges]
        try:
            done, pending = wait(jobs, timeout=3, return_when=FIRST_COMPLETED)
            assert [job.result() for job in done] == [429]
            assert edge.get("/v2/home/a").status_code == 200
        finally:
            (tmp_path / "verifier.release").touch()
        assert [job.result() for job in pending] == [204, 204]
    assert len((tmp_path / "verifier.starts").read_text().splitlines()) == 1


@pytest.mark.parametrize("host", ["kogda-para-nsk.ru", "api.kogda-para-nsk.ru"])
@pytest.mark.parametrize("native_server", [True], indirect=True)
def test_attestation_challenge_is_single_use(edge, native_server, tmp_path, host):
    edge.headers["Host"] = host
    key = install_verifier(tmp_path)
    assert edge.post("/v2/attestation/challenge", headers=nginx.CROSS).status_code == 403
    assert edge.post("/v2/attestation/challenge", headers={"Origin": nginx.SITE["Origin"]}).status_code == 403
    assert edge.get("/v2/attestation/challenge").status_code == 405
    issued = edge.post("/v2/attestation/challenge").json()
    payload = {"package": "ru.whensclass.tested", "challenge": issued["challenge"],
               "signature": "AA==", "chain": ["AA==", "AA=="]}
    assert edge.post("/v2/attestation/complete", json=payload | {"package": "ru.whensclass"}).status_code == 403
    result = edge.post("/v2/attestation/complete", json=payload)
    assert result.status_code == 204 and result.headers["cache-control"] == "no-store"
    assert (tmp_path / "verifier.input").read_text().split() == [
        issued["challenge"], issued["proof"], "AA==", "AA==", "AA==",
    ]
    assert "X-WhensClass-Verified" not in result.headers
    ticket = result.headers["X-WhensClass-Quota"]
    assert edge.post("/v2/attestation/complete", json=payload).status_code == 403
    path = "/v2/home/a"
    statuses = [edge.get(path, headers=signed(key, host, path, ticket)).status_code for _ in range(70)]
    assert 429 in statuses and 200 in statuses
    assert edge.get("/v2/home/a").status_code == 200
    log = (tmp_path / "whensclass.access.log").read_text()
    assert "android-new" in log and "android-repeat" in log and ticket not in log


@pytest.mark.parametrize("edge", ["catalogs"], indirect=True)
def test_catalogs_leave_room_for_schedules_on_both_hosts(edge):
    main = {"Host": "kogda-para-nsk.ru"}
    # Без очереди преподавателей можно выбрать и после исчерпания малого запаса.
    for _ in range(5):
        assert edge.get("/v2/teachers", headers=nginx.SITE).status_code == 200
    tag = edge.get("/v2/home/a", headers=nginx.API).headers["etag"]
    # Очередь расписания должна заполниться независимо от предыдущих чтений списка.
    for _ in range(9):
        assert edge.get("/v2/home/a", headers=nginx.API | {"If-None-Match": tag}).status_code == 304

    for path in ("/v1/exams", "/v1/teachers"):
        assert edge.get(path, headers=main).status_code == 200
    for path in ("/v2/teachers", "/v2/retakes"):
        assert edge.get(path, headers=nginx.SITE).status_code == 200
    assert edge.get("/v2/exams", headers=nginx.SITE).status_code == 429
    assert edge.get("/v1/rooms?date=2026-12-13", headers=main).status_code == 429

    # Проверка версии не зависит от короткого пика справочников.
    assert edge.get("/v1/app", headers=main).status_code == 200
    assert edge.get("/v2/app", headers=nginx.SITE).status_code == 200
    assert edge.get("/v2/app", headers=nginx.SITE).status_code == 429
    for path in ("/v2/meta", "/v2/groups", "/v2/home/a", "/v2/schedule/a"):
        assert edge.get(path, headers=nginx.SITE).status_code == 200
    assert edge.get("/v1/schedule/a", headers=main).status_code == 200
    assert edge.get("/v1/teacher/unknown", headers=main).status_code == 404


def android_ticket(edge, tmp_path):
    key = install_verifier(tmp_path)
    challenge = edge.post("/v2/attestation/challenge", headers=nginx.API).json()["challenge"]
    payload = {"package": "ru.whensclass.tested", "challenge": challenge,
               "signature": "AA==", "chain": ["AA==", "AA=="]}
    ticket = edge.post("/v2/attestation/complete", headers=nginx.API, json=payload).headers["X-WhensClass-Quota"]
    return key, ticket


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("edge", ["primary"], indirect=True)
def test_catalog_reserve_cannot_be_spent_on_schedules(edge, tmp_path):
    key, ticket = android_ticket(edge, tmp_path)
    main = {"Host": "kogda-para-nsk.ru"}

    def android(path):
        proof = signed(key, nginx.API["Host"], path, ticket)
        return edge.get(path, headers=nginx.API | proof).status_code

    assert edge.get("/v1/schedule/a", headers=main).status_code == 200
    for path in ("/v2/groups", "/v2/home/a", "/v2/schedule/a"):
        assert edge.get(path, headers=nginx.SITE).status_code == 200
    assert edge.get("/v1/teacher/unknown", headers=main).status_code == 429
    assert edge.get("/v2/home/a", headers=nginx.SITE).status_code == 429
    assert android("/v2/home/a") == 200
    assert android("/v2/home/a") == 200
    assert android("/v2/home/a") == 429

    # Оба домена используют один остаток. У подписанного запроса есть свой резерв.
    assert edge.get("/v1/teachers", headers=main).status_code == 200
    for path in ("/v2/exams", "/v2/retakes"):
        assert edge.get(path, headers=nginx.SITE).status_code == 200
    assert edge.get("/v2/teachers", headers=nginx.SITE).status_code == 429
    assert android("/v2/teachers") == 200
    assert android("/v2/exams") == 429
    assert edge.get("/v1/app", headers=main).status_code == 200
    assert edge.get("/v2/meta", headers=nginx.SITE).status_code == 200


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("edge", ["checks"], indirect=True)
def test_version_and_freshness_leave_room_for_schedules(edge, tmp_path):
    key, ticket = android_ticket(edge, tmp_path)
    main = {"Host": "kogda-para-nsk.ru"}
    host = nginx.API["Host"]
    path = "/v2/home/a"

    def android(target):
        return edge.get(target, headers=nginx.API | signed(key, host, target, ticket)).status_code

    assert edge.get("/v1/app", headers=main).status_code == 200
    assert edge.get("/v2/meta", headers=nginx.SITE).status_code == 200
    cookie = {"Cookie": "__Host-wc-session=" + edge.cookies.get("__Host-wc-session")}
    edge.cookies.clear()
    assert edge.get("/v1/schedule/a", headers=main).status_code == 200
    for target in ("/v2/schedule/a", "/v2/exams", "/v2/teachers"):
        assert edge.get(target, headers=nginx.SITE | cookie).status_code == 200
    assert edge.get(path, headers=nginx.SITE | cookie).status_code == 429
    assert android(path) == 200
    assert android(path) == 200
    assert android(path) == 429

    # Дополнительный запас доступен только для проверок и ограничен общим потолком.
    assert edge.get("/v2/app", headers=nginx.SITE | cookie).status_code == 200
    assert edge.get("/v1/meta", headers=main).status_code == 200
    assert edge.get("/v1/meta", headers=main).status_code == 429
    assert android("/v2/meta") == 429


def browser_session(edge, headers):
    response = edge.get("/v2/meta", headers=headers)
    assert response.status_code == 200
    cookie = response.headers["set-cookie"].split(";")[0]
    edge.cookies.clear()
    return headers | {"Cookie": cookie}


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("edge", ["reserve-peak"], indirect=True)
def test_cached_lists_share_a_separate_peak_only_after_verification(edge, tmp_path):
    key, ticket = android_ticket(edge, tmp_path)

    def android(path):
        proof = signed(key, nginx.API["Host"], path, ticket)
        return edge.get(path, headers=nginx.API | proof).status_code

    site = browser_session(edge, nginx.SITE)
    legacy = browser_session(edge, {"Host": "kogda-para-nsk.ru"} | nginx.SAME)
    for _ in range(4):
        assert edge.get("/v2/schedule/a", headers=site).status_code == 200
    assert edge.get("/v1/rooms", headers=legacy).status_code == 429
    assert edge.get("/v2/exams", headers=nginx.API).status_code == 429
    assert edge.get("/v2/exams", headers=site | {"Cookie": site["Cookie"] + "x"}).status_code == 429
    assert edge.get("/v2/exams", headers=nginx.API | {"X-WhensClass-Quota": ticket}).status_code == 429
    assert [android("/v2/home/a") for _ in range(3)] == [200, 200, 429]

    for path in ("exams", "retakes", "teachers"):
        assert edge.get(f"/v1/{path}", headers=legacy).status_code == 200
        assert edge.get(f"/v2/{path}", headers=site).status_code == 200
    assert edge.get("/v2/teachers", headers=site).status_code == 429
    assert [android("/v2/exams") for _ in range(3)] == [200, 200, 429]


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("edge", ["reserve", "reserve-peak"], indirect=True)
def test_campus_reserves_follow_verified_sessions_on_both_hosts(edge, tmp_path):
    key, ticket = android_ticket(edge, tmp_path)
    host = nginx.API["Host"]
    main = {"Host": "kogda-para-nsk.ru"}

    path = "/v2/home/a"
    site = browser_session(edge, nginx.SITE)
    legacy = browser_session(edge, main | nginx.SAME)
    assert edge.get("/v1/schedule/a", headers=main).status_code == 200
    response = edge.get(path, headers=nginx.API)
    assert response.status_code == 200
    conditional = {"If-None-Match": response.headers["etag"]}

    # Гостевой запас выбран на обоих доменах. Одного заголовка недостаточно.
    assert edge.get("/v1/meta", headers=main).status_code == 429
    assert edge.get(path, headers=nginx.API | {"X-WhensClass-Quota": ticket}).status_code == 429
    assert edge.get(path, headers=site | {"Cookie": site["Cookie"] + "x"}).status_code == 429
    assert edge.get(path, headers=site | conditional).status_code == 304
    assert edge.get("/v1/schedule/a", headers=legacy).status_code == 200
    assert edge.get(path, headers=site).status_code == 429
    assert edge.get("/v1/meta", headers=legacy).status_code == 429

    # Две корректные подписи получают остаток общего запаса. Повтор подписи идёт гостем.
    proof = nginx.API | signed(key, host, path, ticket)
    assert edge.get(path, headers=proof).status_code == 200
    assert edge.get(path, headers=proof).status_code == 429
    assert edge.get(path, headers=nginx.API | signed(key, host, path, ticket) | conditional).status_code == 304
    assert edge.get(path, headers=nginx.API | signed(key, host, path, ticket)).status_code == 429


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("edge", ["limited"], indirect=True)
def test_android_ticket_expires_and_renews_with_a_new_key(edge, tmp_path):
    keys = [ec.generate_private_key(ec.SECP256R1()) for _ in range(2)]
    verifier = tmp_path / "verifier"
    verifier.write_text('#!/bin/sh\nset -eu\n'
                        f'for key in {encoded_key(keys[0])} {encoded_key(keys[1])}; do\n'
                        '  read -r package nonce fields\n  echo "$nonce $key"\ndone\n')
    verifier.chmod(0o700)
    host = nginx.API["Host"]
    edge.headers["Host"] = host
    path = "/v2/home/a"
    start = int(time.time())

    def issue(at):
        edge.headers["X-Test-Time"] = str(at * 1000)
        challenge = edge.post("/v2/attestation/challenge").json()["challenge"]
        payload = {"package": "ru.whensclass.tested", "challenge": challenge,
                   "signature": "AA==", "chain": ["AA==", "AA=="]}
        reply = edge.post("/v2/attestation/complete", json=payload)
        assert reply.status_code == 204
        ticket = reply.headers["X-WhensClass-Quota"]
        assert int(ticket.split(".")[0]) == at + 1800
        return ticket

    def read(at, key, ticket):
        proof = signed(key, host, path, ticket, offset=at - int(time.time()))
        reply = edge.get(path, headers=proof | {"X-Test-Time": str(at * 1000)})
        assert reply.status_code == 200 and reply.json()["schedule"]["g"] == "a"

    first = issue(start)
    read(start + 1799, keys[0], first)
    read(start + 1800, keys[0], first)
    second = issue(start + 1800)
    read(start + 1801, keys[1], second)
    read(start + 1801, keys[0], first)
    rows = nginx.logged_v2_reads(tmp_path / "whensclass.access.log", 4)
    assert [row.split()[-1].split("-")[0] for row in rows] == ["android", "guest", "android", "guest"]


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("edge", [None, "limited"], indirect=True)
def test_android_quota_requires_a_fresh_signed_request(edge, native_server, tmp_path):
    host = nginx.API["Host"]
    edge.headers["Host"] = host
    key, ticket = android_ticket(edge, tmp_path)
    assert ticket.split(".")[-1] == encoded_key(key)
    path = "/v2/home/a?kind=group&days=7"
    proof = signed(key, host, path, ticket)
    log = tmp_path / "whensclass.access.log"
    requested = 0

    def read(headers, target=path):
        nonlocal requested
        assert edge.get(target, headers=headers).status_code == 200
        requested += 1
        return nginx.logged_v2_reads(log, requested)[-1].split()[-1].split("-")[0]

    assert read({"X-WhensClass-Quota": ticket}) == "guest"
    assert read(proof | {"X-WhensClass-Proof": "bad"}) == "guest"
    other = ec.generate_private_key(ec.SECP256R1())
    assert read(signed(other, host, path, ticket)) == "guest"
    changed = ticket.rsplit(".", 1)[0] + "." + encoded_key(other)
    assert read(signed(other, host, path, changed)) == "guest"
    assert read(signed(key, host, path, ticket, offset=-60)) == "guest"
    assert read(signed(key, host, path, ticket, offset=60)) == "guest"
    assert read(proof, "/v2/schedule/a") == "guest"
    assert read(proof, path.replace("days=7", "days=8")) == "guest"
    main = "kogda-para-nsk.ru"
    assert read(signed(key, main, path, ticket) | {"Host": main}) == "guest"
    assert read(proof) == "android"
    assert read(proof) == "guest"
    assert read(signed(key, host, path, ticket)) == "android"

    shared = signed(key, host, path, ticket)
    with ThreadPoolExecutor(max_workers=4) as pool:
        replies = list(pool.map(lambda _: edge.get(path, headers=shared), range(8)))
    assert all(r.status_code == 200 for r in replies)
    requested += len(replies)
    assert sum("android-" in line for line in nginx.logged_v2_reads(log, requested)[-8:]) == 1
    content = log.read_text()
    assert ticket not in content and encoded_key(key) not in content
    assert shared["X-WhensClass-Proof"] not in content


@pytest.mark.parametrize("native_server", [True], indirect=True)
def test_attestation_failure_does_not_issue_ticket(edge, native_server, tmp_path):
    def attempt(status):
        issued = edge.post("/v2/attestation/challenge")
        assert issued.status_code == 200 and issued.headers["cache-control"] == "no-store"
        payload = {"package": "ru.whensclass.tested", "challenge": issued.json()["challenge"],
                   "signature": "AA==", "chain": ["AA==", "AA=="]}
        result = edge.post("/v2/attestation/complete", json=payload)
        assert result.status_code == status and "X-WhensClass-Quota" not in result.headers
        assert edge.post("/v2/attestation/complete", json=payload).status_code == 403

    attempt(503)
    verifier = tmp_path / "verifier"
    verifier.write_text('#!/bin/sh\nread -r package nonce fields\necho "$nonce deny"\n')
    verifier.chmod(0o700)
    attempt(403)


@pytest.mark.parametrize("native_server", [True], indirect=True)
@pytest.mark.parametrize("fault", ["exit 1", "exec sleep 20", 'echo "$nonce bad"'])
def test_worker_failure_consumes_challenge_and_recovers(edge, native_server, tmp_path, fault):
    verifier = tmp_path / "verifier"
    verifier.write_text(f"#!/bin/sh\nread -r package nonce fields\n{fault}\n")
    verifier.chmod(0o700)

    def request():
        issued = edge.post("/v2/attestation/challenge").json()
        return {"package": "ru.whensclass.tested", "challenge": issued["challenge"],
                "signature": "AA==", "chain": ["AA==", "AA=="]}

    path = "/v2/attestation/complete"
    payload = request()
    result = edge.post(path, json=payload, timeout=12)
    assert result.status_code == 503 and "X-WhensClass-Quota" not in result.headers
    assert edge.get("/v2/home/a").status_code == 200
    install_verifier(tmp_path)
    assert edge.post(path, json=payload).status_code == 403
    assert edge.post(path, json=request()).status_code == 204


@pytest.mark.parametrize("native_server", [True], indirect=True)
def test_worker_reply_must_match_current_challenge(edge, native_server, tmp_path):
    key = ec.generate_private_key(ec.SECP256R1())
    verifier = tmp_path / "verifier"
    verifier.write_text('#!/bin/sh\nwhile read -r package nonce fields; do\n'
                        '  first=${first:-$nonce}\n'
                        f'  echo "$first {encoded_key(key)}"\ndone\n')
    verifier.chmod(0o700)
    for expected in (204, 503, 204):
        challenge = edge.post("/v2/attestation/challenge").json()["challenge"]
        payload = {"package": "ru.whensclass.tested", "challenge": challenge,
                   "signature": "AA==", "chain": ["AA==", "AA=="]}
        result = edge.post("/v2/attestation/complete", json=payload)
        assert result.status_code == expected
        assert ("X-WhensClass-Quota" in result.headers) == (expected == 204)


@pytest.mark.parametrize("native_server", [True], indirect=True)
def test_verifier_success_without_key_is_not_enough(edge, native_server, tmp_path):
    verifier = tmp_path / "verifier"
    verifier.write_text("#!/bin/sh\nread -r line\n")
    verifier.chmod(0o700)
    issued = edge.post("/v2/attestation/challenge").json()
    payload = {"package": "ru.whensclass.tested", "challenge": issued["challenge"],
               "signature": "AA==", "chain": ["AA==", "AA=="]}
    result = edge.post("/v2/attestation/complete", json=payload)
    assert result.status_code == 503 and "X-WhensClass-Quota" not in result.headers
    assert edge.get("/v2/home/a").status_code == 200
