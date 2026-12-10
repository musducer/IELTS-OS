const assert = require('node:assert/strict');

const base = 'http://127.0.0.1:9199/v0/b/demo-ielts-os.appspot.com/o';
const name = `exam-audio/storage-role-matrix-${Date.now()}.mp3`;
const encodedName = encodeURIComponent(name);

function token(claims) {
  const part = value => Buffer.from(JSON.stringify(value)).toString('base64url');
  return `${part({ alg: 'none', typ: 'JWT' })}.${part({ user_id: 'test-user', ...claims })}.signature`;
}

async function request(method, url, claims, body) {
  const headers = {};
  if (claims) headers.Authorization = `Bearer ${token(claims)}`;
  if (body) {
    headers['Content-Type'] = 'multipart/related; boundary=storage-test';
    headers['x-goog-upload-protocol'] = 'multipart';
    body = '--storage-test\r\nContent-Type: application/json\r\n\r\n'
      + '{"contentType":"audio/mpeg"}\r\n'
      + '--storage-test\r\nContent-Type: audio/mpeg\r\n\r\n'
      + body + '\r\n--storage-test--\r\n';
  }
  const response = await fetch(url, { method, headers, body });
  return response.status;
}

(async () => {
  const objectUrl = `${base}/${encodedName}`;
  const uploadUrl = `${base}?name=${encodedName}&uploadType=media`;
  const student = { email: 'student@example.test' };
  const legacyDomain = { email: 'unclaimed@ielts.os' };
  const teacher = { email: 'claimed@example.test', teacher: true };

  assert.equal(await request('POST', uploadUrl, null, 'audio'), 403, 'anonymous upload');
  assert.equal(await request('POST', uploadUrl, student, 'audio'), 403, 'student upload');
  assert.equal(await request('POST', uploadUrl, legacyDomain, 'audio'), 403, 'unclaimed domain upload');
  assert.equal(await request('POST', uploadUrl, teacher, 'audio'), 200, 'claimed teacher upload');
  assert.equal(await request('GET', `${objectUrl}?alt=media`, null), 200, 'public audio get');
  assert.equal(await request('GET', `${base}?prefix=exam-audio%2F`, null), 403, 'public list');
  assert.equal(await request('DELETE', objectUrl, student), 403, 'student delete');
  assert.equal(await request('DELETE', objectUrl, teacher), 204, 'claimed teacher delete');
  console.log('Storage role matrix passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
