import { appendFileSync, readFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const servedFrom = dirname(fileURLToPath(import.meta.url))
const responseLog = process.env.STUDIO_FIXTURE_SERVER_LOG

const server = createServer((request, response) => {
  if (responseLog) {
    appendFileSync(responseLog, `${JSON.stringify({ url: request.url, served_from: servedFrom })}\n`)
  }
  response.writeHead(200, { 'content-type': 'text/html', 'x-served-from': servedFrom })
  response.end(readFileSync(join(servedFrom, 'index.html')))
})

server.listen(Number(process.env.STUDIO_FIXTURE_PORT), '127.0.0.1')
