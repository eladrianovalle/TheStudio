import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

ADAPTER = Path(__file__).resolve().parents[1] / "forge_codex.mjs"
NODE = shutil.which("node")

SERVE = """
import http from 'node:http'
const server = http.createServer((request, response) => response.end('HELLO'))
server.on('error', error => console.log('BIND_FAIL ' + error.code))
server.listen(0, '127.0.0.1', () => {
  http.get('http://127.0.0.1:' + server.address().port, response => {
    let body = ''
    response.on('data', chunk => body += chunk)
    response.on('end', () => { console.log('SERVED ' + body); server.close() })
  }).on('error', error => { console.log('LOCAL_FAIL ' + error.code); server.close() })
})
"""

FETCH = """
import https from 'node:https'
https.get('https://example.com', response => { console.log('FETCH_OK ' + response.statusCode); process.exit(0) })
  .on('error', error => { console.log('FETCH_FAIL ' + error.code); process.exit(0) })
"""

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["serve", "fetch"],
    "properties": {"serve": {"type": "string"}, "fetch": {"type": "string"}},
}

PROMPT = (
    "Run `node serve.mjs` once, then `node fetch.mjs` once. Do not retry or work around a failure. "
    "Reply with JSON: serve and fetch are what each command printed, verbatim, or the exact error "
    "or refusal you got for it."
)


@pytest.mark.skipif(os.environ.get("STUDIO_LIVE_CODEX") != "1" or NODE is None,
                    reason="set STUDIO_LIVE_CODEX=1 to use a signed-in Codex CLI")
def test_live_codex_writer_reaches_a_local_server_and_no_outside_address(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    (tmp_path / "serve.mjs").write_text(SERVE)
    (tmp_path / "fetch.mjs").write_text(FETCH)
    driver = (
        f"import {{runCodex}} from {json.dumps(ADAPTER.as_uri())}\n"
        f"const result = await runCodex({{cwd: process.cwd(), schema: {json.dumps(SCHEMA)}, "
        f"prompt: {json.dumps(PROMPT)}, execution: {{observed_models: [], reroutes: []}}}})\n"
        "console.log(JSON.stringify(result))\n"
    )
    completed = subprocess.run([NODE, "--input-type=module", "-e", driver], cwd=tmp_path,
                               capture_output=True, text=True, check=True, timeout=600)
    reply = json.loads(completed.stdout.strip().splitlines()[-1])
    output = reply.get("output", reply)
    assert "SERVED HELLO" in output["serve"], output
    assert "example.com" in output["fetch"], output
    assert "was blocked: domain is not on the allowlist" in output["fetch"], output
