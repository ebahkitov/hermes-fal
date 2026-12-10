const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const { test } = require('node:test')

const entry = path.join(__dirname, '../desktop/plugin.js')
const original = fs.readFileSync(entry, 'utf8')
const transformed = original
  .replace(/^import React,.*from 'react'\r?\n/m, '')
  .replace(/^import \{[\s\S]*?\} from '@hermes\/plugin-sdk'\r?\n/m, '')
  .replace('export default {', 'const plugin = {')
  + '\nglobalThis.testApi = { createSessionClient, validateValues, modelQualities, availableResolutions, plugin };'

function bridgeFixture() {
  const state = { session: 'chat-a', profile: 'default', connection: 'computer-a', epoch: 1, busy: {} }
  const atom = key => ({ get: () => state[key] })
  const calls = []
  const bridge = {
    state: { focusedSessionId: atom('session'), focusedSessionProfile: atom('profile'),
      connectionId: atom('connection'), busyBySession: atom('busy') },
    request: async (method, params) => { calls.push({ method, params }); return {} }
  }
  return { state, bridge, calls, epoch: () => state.epoch }
}

const initial = bridgeFixture()
const sandbox = {
  React: { createElement: () => null }, host: initial.bridge,
  gatewayActivationEpoch: initial.epoch,
  COMPOSER_AREAS: { bottom: 'composer.bottom' },
  useState() {}, useEffect() {}, useRef() {}, useValue() {}, pluginSettingsHref() {},
  Button() {}, Input() {}, Select() {}, SelectContent() {}, SelectItem() {}, SelectTrigger() {}, SelectValue() {}
}
vm.runInNewContext(transformed, sandbox, { filename: entry })
const api = sandbox.testApi
const values = {
  model: 'fal-ai/flux-2/klein/9b', quality: 'fast', resolution: 1024,
  aspect_ratio: 'square', num_images: 1, output_format: 'png', max_estimate_usd: 0.02
}
const catalog = [
  { id: 'fal-ai/flux-2/klein/9b', display: 'Klein', quality_steps: { fast: 4, balanced: 6, high: 8 } },
  { id: 'fal-ai/flux-2', display: 'Flux 2', quality_steps: { fast: 20, balanced: 28, high: 40 } }
]
const snapshot = session => ({ settings: values, defaults: values, catalog, key_configured: true,
  consent: 'required', session_id: session, version: 'fixture' })

test('panel registers in supported composer surface and stays opt-in', () => {
  const registered = []
  api.plugin.register({ register: item => registered.push(item) })
  assert.equal(registered.length, 1)
  assert.equal(registered[0].area, 'composer.bottom')
  assert.equal(api.plugin.defaultEnabled, false)
  assert.equal(api.plugin.id, 'fal-safe')
})

test('RPC unsupported: do not call plugin methods or mutate settings', async () => {
  const f = bridgeFixture()
  f.bridge.request = async method => { f.calls.push(method); return { capabilities: [] } }
  const client = api.createSessionClient(f.bridge, f.epoch)
  await assert.rejects(client.load(client.capture()), error => error.code === 'unsupported_host')
  assert.deepEqual(f.calls, ['runtime.describe'])
})

test('switch during capability read cannot load another chat', async () => {
  const f = bridgeFixture()
  f.bridge.request = async method => {
    f.calls.push(method)
    f.state.session = 'chat-b'
    return { capabilities: ['plugin-rpc-v1'] }
  }
  const client = api.createSessionClient(f.bridge, f.epoch)
  await assert.rejects(client.load(client.capture()), error => error.code === 'stale')
  assert.deepEqual(f.calls, ['runtime.describe'])
})

test('loaded snapshot must name the exact requested chat', async () => {
  const f = bridgeFixture()
  f.bridge.request = async method => method === 'runtime.describe'
    ? { capabilities: ['plugin-rpc-v1'] } : snapshot('chat-b')
  const client = api.createSessionClient(f.bridge, f.epoch)
  await assert.rejects(client.load(client.capture()), error => error.code === 'invalid_snapshot')
})

test('same chat name on another machine and epoch blocks stale save before request', async () => {
  const f = bridgeFixture()
  const client = api.createSessionClient(f.bridge, f.epoch)
  const scope = client.capture()
  f.state.connection = 'computer-b'
  f.state.epoch += 1
  await assert.rejects(client.mutate(scope, 'set', { scope: 'chat', values }), error => error.code === 'stale')
  assert.equal(f.calls.length, 0)
})

test('an in-flight save stays addressed to old chat and its answer is discarded after switch', async () => {
  const f = bridgeFixture()
  let finish
  f.bridge.request = (method, params) => {
    f.calls.push({ method, params })
    return new Promise(resolve => { finish = resolve })
  }
  const client = api.createSessionClient(f.bridge, f.epoch)
  const pending = client.mutate(client.capture(), 'set', { scope: 'chat', values })
  assert.equal(f.calls[0].params.session_id, 'chat-a')
  f.state.session = 'chat-b'
  finish(snapshot('chat-a'))
  await assert.rejects(pending, error => error.code === 'stale')
  assert.equal(f.calls.length, 1)
})

test('busy chat and absent chat cannot mutate', async () => {
  const f = bridgeFixture()
  const client = api.createSessionClient(f.bridge, f.epoch)
  f.state.busy = { 'chat-a': true }
  await assert.rejects(client.mutate(client.capture(), 'reset'), error => error.code === 'busy')
  f.state.session = null
  await assert.rejects(client.mutate(client.capture(), 'set'), error => error.code === 'stale')
  assert.equal(f.calls.length, 0)
})

test('quality comes from model catalog; budget and model constraints are validated', () => {
  assert.deepEqual(Array.from(api.modelQualities(catalog[0])), ['fast', 'balanced', 'high'])
  assert.equal(api.validateValues(values, catalog).max_estimate_usd, 0.02)
  assert.throws(() => api.validateValues({ ...values, max_estimate_usd: '' }, catalog), error => error.code === 'invalid_budget')
  assert.throws(() => api.validateValues({ ...values, max_estimate_usd: 11 }, catalog), error => error.code === 'invalid_budget')
  assert.throws(() => api.validateValues({ ...values, model: 'unknown' }, catalog), error => error.code === 'invalid_model')
  assert.throws(() => api.validateValues({ ...values, model: 'fal-ai/flux-2', resolution: 512, aspect_ratio: 'landscape' }, catalog), error => error.code === 'invalid_values')
  assert.equal(api.validateValues({ ...values, model: 'fal-ai/flux-2', resolution: 512 }, catalog).resolution, 512)
})

test('UI contains no API key storage or direct generation request', () => {
  assert.equal(/localStorage|sessionStorage|FAL_KEY|api_key|Authorization/.test(original), false)
  assert.equal(/queue\.fal\.run|fal\.run\//.test(original), false)
})
