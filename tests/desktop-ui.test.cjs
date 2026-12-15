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
  + '\nglobalThis.testApi = { matchesTool, StackEditor, RateCard, photoChoices, NativeControls, FalPanel, createSessionClient, createCatalogClient, quickModels, familyModels, createDraftPreview, billingView, modelSelectors, chooseModel, russianLabel, priceLabel, estimateLabel, validateValues, modelQualities, qualityLabel, qualityChoices, availableResolutions, availableRatios, availableCounts, availableFormats, imageSize, ratioLabel, resolutionLabel, FalPopover, nativeSettingsHref, FalSettingsPage, plugin };'

function bridgeFixture() {
  const state = { session: 'chat-a', profile: 'default', connection: 'computer-a', epoch: 1, busy: {} }
  const atom = key => ({ get: () => state[key] })
  const calls = []
  const bridge = {
    state: { focusedSessionId: atom('session'), focusedSessionProfile: atom('profile'), profile: atom('profile'),
      connectionId: atom('connection'), busyBySession: atom('busy') },
    request: async (method, params) => { calls.push({ method, params }); return {} }
  }
  return { state, bridge, calls, epoch: () => state.epoch }
}

const initial = bridgeFixture()
const sandbox = {
  React: { createElement: (type, props, ...children) => ({ type, props: { ...props, children } }) }, host: initial.bridge,
  gatewayActivationEpoch: initial.epoch,
  useGatewayActivationEpoch: initial.epoch,
  COMPOSER_AREAS: { actions: 'composer.actions' },
  SETTINGS_PLUGINS_AREA: 'settings.plugins',
  URL, useState() {}, useEffect() {}, useRef() {}, useValue() {},
  pluginSettingsHref: id => `/settings?tab=plugins&plugin=${id}`,
  Button() {}, Input() {}, Select() {}, SelectContent() {}, SelectItem() {}, SelectTrigger() {}, SelectValue() {},
  Popover() {}, PopoverTrigger() {}, PopoverContent() {}
}
vm.runInNewContext(transformed, sandbox, { filename: entry })
const api = sandbox.testApi
const values = {
  model: 'fal-ai/flux-2/klein/9b', quality: 'fast', resolution: 1024,
  aspect_ratio: 'square', num_images: 1, output_format: 'png', max_estimate_usd: 0.02
}
const ratioOptions = [
  { value: 'square', label: '1:1' }, { value: 'landscape', label: '3:2' },
  { value: 'portrait', label: '2:3' }, ...['4:3', '3:4', '16:9', '9:16', '21:9', '9:21']
    .map(value => ({ value, label: value }))
]
// Explicit backend fixtures, not a second geometry implementation in the UI.
const imageSizes = {
  square: { '512': { width: 512, height: 512 }, '1024': { width: 1024, height: 1024 }, '2048': { width: 2048, height: 2048 } },
  landscape: { '512': { width: 512, height: 336 }, '1024': { width: 1024, height: 688 }, '2048': { width: 2048, height: 1360 } },
  portrait: { '512': { width: 336, height: 512 }, '1024': { width: 688, height: 1024 }, '2048': { width: 1360, height: 2048 } },
  '4:3': { '1024': { width: 1024, height: 768 }, '2048': { width: 2048, height: 1536 } },
  '3:4': { '1024': { width: 768, height: 1024 }, '2048': { width: 1536, height: 2048 } },
  '16:9': { '1024': { width: 1024, height: 576 }, '2048': { width: 2048, height: 1152 } },
  '9:16': { '1024': { width: 576, height: 1024 }, '2048': { width: 1152, height: 2048 } },
  '21:9': { '1536': { width: 1536, height: 656 }, '2048': { width: 2048, height: 880 } },
  '9:21': { '1536': { width: 656, height: 1536 }, '2048': { width: 880, height: 2048 } }
}
for (const sizes of Object.values(imageSizes)) {
  const numeric = Object.keys(sizes).map(Number).sort((a, b) => a - b)
  sizes.auto = sizes[numeric[0]]
  sizes.max = sizes[numeric[numeric.length - 1]]
}
const fluxSizes = JSON.parse(JSON.stringify(imageSizes))
delete fluxSizes.landscape['512']
delete fluxSizes.portrait['512']
fluxSizes.landscape.auto = fluxSizes.landscape['1024']
fluxSizes.portrait.auto = fluxSizes.portrait['1024']
const catalog = [
  { id: 'fal-ai/flux-2/klein/9b', display: 'Klein', quality_steps: { fast: 4, balanced: 6, high: 8 },
    max_images: 4, aspect_ratios: ratioOptions, image_sizes: imageSizes, output_formats: ['png', 'jpeg', 'webp'] },
  { id: 'fal-ai/flux-2', display: 'Flux 2', quality_steps: { fast: 20, balanced: 28, high: 40 },
    max_images: 4, aspect_ratios: ratioOptions, image_sizes: fluxSizes, output_formats: ['png', 'jpeg', 'webp'] }
]
const snapshot = session => ({ settings: values, defaults: values, catalog, key_configured: true, image_source:'fal',
  consent: 'required', session_id: session, version: 'fixture' })

test('FAL badge is gray by default and blue only when opted in', () => {
  const badge = options => api.FalPopover({open:false,...options}).props.children[0].props.children[0].props
  assert.equal(badge({})['aria-pressed'],false)
  assert.equal(badge({active:true})['aria-pressed'],true)
  assert.equal(badge({active:true}).style.backgroundColor,'#1d4ed8')
  assert.equal(badge({}).style.backgroundColor,'rgba(128,128,128,0.12)')
})

test('panel registers in supported composer surface and stays opt-in', () => {
  const registered = []
  api.plugin.register({ register: item => registered.push(item) })
  assert.equal(registered.length, 2)
  assert.equal(registered[0].area, 'composer.actions')
  assert.equal(registered[1].area, 'settings.plugins')
  assert.equal(registered[1].id, 'settings')
  assert.equal(api.plugin.defaultEnabled, false)
  assert.equal(api.plugin.id, 'fal-safe')
})

test('settings page uses the supported registration API when available', () => {
  const pages = []
  api.plugin.register({ register() {}, registerSettingsPage: page => pages.push(page) })
  assert.equal(pages.length, 1)
  assert.equal(pages[0].id, 'settings')
  assert.equal(pages[0].title, 'FAL — изображения')
})

test('quick menu retains a hidden current model without silently choosing another', () => {
  const result = api.quickModels({ catalog, enabled_ids: ['fal-ai/flux-2'] }, values.model)
  assert.deepEqual(Array.from(result, row => row.id), catalog.map(row => row.id))
  assert.equal(result[0].previouslySelected, true)
  assert.equal(result[1].previouslySelected, false)
  assert.deepEqual(Array.from(api.quickModels({ catalog, enabled_ids: [] }, values.model), row => row.id), [values.model])
})

test('catalog read needs no chat, but refuses stale profile, connection or activation', async () => {
  const fixture = bridgeFixture()
  fixture.state.session = null
  const result = { models: [], enabled_ids: [], stale: false }
  fixture.bridge.request = async (method, params) => {
    fixture.calls.push({ method, params })
    return method === 'runtime.describe' ? { capabilities: ['plugin-rpc-v1'] } : result
  }
  const client = api.createCatalogClient(fixture.bridge, fixture.epoch)
  assert.equal(await client.load(client.capture(), true), result)
  assert.deepEqual(JSON.parse(JSON.stringify(fixture.calls[1])), { method: 'plugin.fal-safe.catalog.get', params: { refresh: true } })
  for (const key of ['profile', 'connection', 'epoch']) {
    const scope = client.capture()
    fixture.state[key] = typeof fixture.state[key] === 'number' ? fixture.state[key] + 1 : fixture.state[key] + '-other'
    const before = fixture.calls.length
    await assert.rejects(client.save(scope, [], []), error => error.code === 'stale')
    assert.equal(fixture.calls.length, before)
  }
})

test('catalog save rejects unsupported ids before RPC and discards stale response', async () => {
  const fixture = bridgeFixture()
  const client = api.createCatalogClient(fixture.bridge, fixture.epoch)
  const models = [{ id: 'checked', supported: true }, { id: 'new', supported: false }]
  await assert.rejects(client.save(client.capture(), ['new'], models), error => error.code === 'invalid_snapshot')
  assert.equal(fixture.calls.length, 0)
  fixture.bridge.request = async (method, params) => {
    fixture.calls.push({ method, params })
    fixture.state.profile = 'other'
    return { models, enabled_ids: ['checked'] }
  }
  await assert.rejects(client.save(client.capture(), ['checked', 'checked'], models), error => error.code === 'stale')
  assert.deepEqual(JSON.parse(JSON.stringify(fixture.calls[0])), { method: 'plugin.fal-safe.catalog.set', params: { enabled_ids: ['checked'] } })
})

test('one stack editor, no favorites list, stale billing ignored', async () => {
  const savedHooks = { useState: sandbox.useState, useRef: sandbox.useRef, useEffect: sandbox.useEffect }
  const priorRequest = initial.bridge.request
  const state = [], refs = [], effects = [], calls = []
  let stateIndex = 0, refIndex = 0, mounted = false
  let holdBilling = false, finishBilling
  let server = { models: [
    { id: 'existing', display: 'Existing', supported: false, reason: 'model_contract_unavailable' },
    { id: 'available', display: 'Available', supported: true },
    { id: 'unverified', display: 'Unverified', supported: false }
  ], enabled_ids: ['existing'], billing_key_configured: false,
    stacks:{economy:['available'],standard:['available'],pro:['available'],custom:[]},
    choices:[{id:'available',label:'Available'}],limits:{economy:.03,standard:.1,pro:.5,custom:.03} }
  sandbox.useState = initialValue => {
    const index = stateIndex++
    if (!(index in state)) state[index] = initialValue
    return [state[index], value => { state[index] = typeof value === 'function' ? value(state[index]) : value }]
  }
  sandbox.useRef = initialValue => { const index = refIndex++; return refs[index] || (refs[index] = { current: initialValue }) }
  sandbox.useEffect = callback => { if (!mounted) effects.push(callback) }
  initial.bridge.request = async (method, params) => {
    calls.push({ method, params })
    if (method === 'runtime.describe') return { capabilities: ['plugin-rpc-v1'] }
    if (method.endsWith('billing.get')) return holdBilling ? new Promise(resolve => { finishBilling = resolve })
      : { status: 'ok', cost_total: '0.04', currency: 'USD', matched_count: 1, requested_count: 1 }
    if (method.endsWith('.set')) server = { ...server, stacks:params.stacks }
    return server
  }
  const render = () => { stateIndex = 0; refIndex = 0; return api.FalSettingsPage() }
  const allNodes = node => !node || typeof node !== 'object' ? [] : [node, ...(node.props?.children || []).flat(Infinity).flatMap(allNodes)]
  const input = (tree, name) => allNodes(tree).find(node => node.type === 'input' && node.props['aria-label'].includes(name))
  const save = tree => allNodes(tree).find(node => node.type === sandbox.Button && node.props.children[0] === 'Сохранить избранное')
  try {
    render(); mounted = true
    for (const effect of effects) effect()
    await new Promise(setImmediate)
    let tree = render()
    assert.ok(allNodes(tree).some(node => node.props?.children?.some(child => typeof child === 'string' && child.includes('Ключ биллинга не добавлен'))))
    assert.equal(save(tree),undefined)
    assert.equal(input(tree,'Existing'),undefined)
    assert.equal(input(tree,'Available'),undefined)
    assert.equal(allNodes(tree).filter(n=>n.type===api.StackEditor).length,1)
    assert.equal(allNodes(tree).some(node=>node.props?.children?.includes('Проверить биллинг')),false)
    const editor=allNodes(tree).find(n=>n.type===api.StackEditor)
    await editor.props.onSave({...server.stacks,custom:['available']},server.limits)
    assert.deepEqual(server.stacks.custom,['available'])
    assert.deepEqual(server.enabled_ids,['existing'])
    assert.equal(calls.filter(call=>call.method.endsWith('.set')).length,1)
    assert.equal(api.matchesTool({operation:'inpaint',special:true},'mask',false),true)
    assert.equal(api.matchesTool({operation:'layers',special:true},'upscale',true),false)
    assert.equal(api.matchesTool({operation:'clarity',special:true},'upscale',false),true)
    assert.equal(api.matchesTool({},'chosen',false),false)
    server = { ...server, billing_key_configured: true }
    const refresh = allNodes(render()).find(node => node.type === sandbox.Button && node.props.children[0] === 'Обновить каталог')
    refresh.props.onClick()
    await new Promise(setImmediate)
    assert.ok(allNodes(render()).some(node => node.props?.children?.includes('Ключ биллинга добавлен.')))
    const bill = allNodes(render()).find(node => node.type === sandbox.Button && node.props.children[0] === 'Проверить биллинг')
    await bill.props.onClick()
    assert.ok(allNodes(render()).some(node => node.props?.children?.includes('Подтверждённые списания')))
    assert.ok(allNodes(render()).some(node => node.props?.children?.includes('$0,04')))
    holdBilling = true
    const updateBill = allNodes(render()).find(node => node.type === sandbox.Button && node.props.children[0] === 'Обновить списания')
    const oldBill = updateBill.props.onClick()
    const reload = allNodes(render()).find(node => node.type === sandbox.Button && node.props.children[0] === 'Обновить каталог')
    reload.props.onClick()
    await new Promise(setImmediate)
    finishBilling({ status: 'ok', cost_total: '999', currency: 'USD', matched_count: 1, requested_count: 1 })
    await oldBill
    assert.equal(allNodes(render()).some(node => node.props?.children?.includes('$999')), false)
  } finally {
    Object.assign(sandbox, savedHooks)
    initial.bridge.request = priorRequest
  }
})

test('billing only shows valid confirmed USD totals; missing or invalid values never become zero', () => {
  const ok = { status: 'ok', cost_total: '0.123456789', currency: 'USD', matched_count: 2, requested_count: 2 }
  assert.equal(api.billingView(ok).amount, '$0,123456789')
  assert.equal(api.billingView({ ...ok, cost_total: '0' }).amount, '$0')
  for (const cost_total of [null, '', 'NaN', 'Infinity', '-1', NaN, Infinity, '1e999']) {
    assert.equal(api.billingView({ ...ok, cost_total }).amount, null)
  }
  for (const status of ['not_yet_rated', 'no_requests', 'permission_denied', 'unknown', 'invalid_response']) {
    assert.equal(api.billingView({ ...ok, status }).amount, null)
  }
  assert.equal(api.billingView({ ...ok, currency: 'EUR' }).amount, null)
  assert.equal(api.billingView({ ...ok, matched_count: 1 }).amount, null)
  const partial = api.billingView({ ...ok, status: 'partial', known_cost_total: '0.02', matched_count: 1 })
  assert.equal(partial.amount, '$0,02')
  assert.match(partial.label, /только часть/)
  assert.match(api.billingView({ status: 'permission_denied' }).label, /403/)
  assert.equal(api.billingView({ status: 'partial', currency: 'USD', known_cost_total: 'NaN' }).amount, null)
})

test('billing RPC stays on the selected registry route and discards a changed profile response', async () => {
  const f = bridgeFixture()
  const route = { connectionId: 'computer-a', profile: 'default', targetProfile: 'backend-default' }
  f.bridge.profileRoutes = async () => [route]
  f.bridge.requestProfile = async (target, method, params, timeout, options) => {
    f.calls.push({ target, method, params, options })
    f.state.profile = 'different'
    return { status: 'ok', cost_total: '100', currency: 'USD', matched_count: 1, requested_count: 1 }
  }
  const client = api.createCatalogClient(f.bridge, f.epoch)
  await assert.rejects(client.billing(client.capture()), error => error.code === 'stale')
  assert.equal(f.calls[0].method, 'plugin.fal-safe.billing.get')
  assert.deepEqual(JSON.parse(JSON.stringify(f.calls[0].target)), route)
  assert.deepEqual(JSON.parse(JSON.stringify(f.calls[0].params)), {})
  assert.equal(f.calls[0].options, undefined)
})

test('favorites choose families while all reviewed versions remain selectable inside', () => {
  const rows = [
    { id: 'g26', family_label: 'GPT Image', version: '2.6', variant: 'sunburst', catalog_available: true },
    { id: 'g25', family_label: 'GPT Image', version: '2.5', variant: 'sunburst', catalog_available: true },
    { id: 'g20', family_label: 'GPT Image', version: '2.0', variant: 'default', catalog_available: false, catalog_reason: 'model_contract_unavailable' },
    { id: 'nano3', family_label: 'Nano Banana', version: '3', variant: 'default', catalog_available: true }
  ]
  const menu = api.familyModels({ catalog: rows, enabled_ids: ['g26'] }, 'g26')
  assert.deepEqual(Array.from(menu, row => row.id), ['g26', 'g25', 'g20'])
  const options = api.modelSelectors(menu, 'g26')
  assert.deepEqual(Array.from(options.versions, row => row.label), ['2.6', '2.5', '2.0'])
  assert.equal(options.versions[1].disabled, false)
  assert.equal(options.versions[2].disabled, true)
  assert.match(options.versions[2].reason, /описание параметров/)
  assert.equal(api.chooseModel(menu, 'g26', 'GPT Image', '2.5'), 'g25')
  assert.equal(api.chooseModel(menu, 'g26', 'GPT Image', '2.0'), null)
  const hidden = api.familyModels({ catalog: rows, enabled_ids: ['nano3'] }, 'g25')
  assert.equal(hidden.find(row => row.id === 'g25').previouslySelected, true)
  assert.deepEqual(Array.from(api.modelSelectors(hidden, 'g25').families, row => row.label), ['GPT Image', 'Nano Banana'])
})

test('draft price debounces 500ms, clears immediately and discards older or other-chat answers', async () => {
  const timers = new Map(), answers = [], cleared = [], pending = [], dispatched = []
  let next = 0, currentChat = 'A'
  const client = {
    current: scope => scope.session === currentChat,
    preview: (scope, settings) => new Promise(resolve => dispatched.push({ scope, settings, resolve }))
  }
  const controller = api.createDraftPreview(client, { clear: () => cleared.push(true), pending: value => pending.push(value), result: value => answers.push(value) },
    (callback, delay) => { assert.equal(delay, 500); timers.set(++next, callback); return next }, id => timers.delete(id))
  const first = { ...values, model: 'saved-klein' }, second = { ...values, model: 'draft-nano' }
  controller.update({ session: 'A' }, first)
  controller.update({ session: 'A' }, second)
  assert.equal(cleared.length, 2)
  assert.equal(timers.size, 1)
  assert.equal(dispatched.length, 0)
  const firstTimer = [...timers.values()][0]; timers.clear()
  const older = firstTimer()
  assert.equal(dispatched[0].settings.model, 'draft-nano')
  controller.update({ session: 'A' }, { ...second, quality: 'high' })
  const secondTimer = [...timers.values()][0]; timers.clear()
  const newer = secondTimer()
  dispatched[1].resolve({ session_id: 'A', price_preview: { estimated_usd: 0.4, currency: 'USD' } })
  await newer
  dispatched[0].resolve({ session_id: 'A', price_preview: { estimated_usd: 0.006, currency: 'USD' } })
  await older
  assert.equal(answers.length, 1)
  assert.equal(answers[0].price_preview.estimated_usd, 0.4)
  assert.equal(JSON.parse(answers[0].signature).quality, 'high')
  controller.update({ session: 'A' }, first)
  const lastTimer = [...timers.values()][0]; timers.clear()
  const last = lastTimer()
  currentChat = 'B'
  dispatched[2].resolve({ session_id: 'A', price_preview: { estimated_usd: 0.006 } })
  await last
  assert.equal(answers.length, 1)
  assert.equal(pending.filter(value => value === false).length, 1)
  controller.stop()
})

test('settings preview is a scoped read-only call and rejects another chat result', async () => {
  const f = bridgeFixture()
  f.bridge.profileRoutes = async () => [{ connectionId: 'computer-a', profile: 'default', targetProfile: 'default' }]
  f.bridge.requestProfile = async (route, method, params, timeout, options) => {
    f.calls.push({ method, params, options })
    return { session_id: 'other-chat', price_preview: null }
  }
  const client = api.createSessionClient(f.bridge, f.epoch)
  await assert.rejects(client.preview(client.capture(), values), error => error.code === 'invalid_snapshot')
  assert.equal(f.calls[0].method, 'plugin.fal-safe.settings.preview')
  assert.equal(f.calls[0].params.session_id, 'chat-a')
  assert.equal(f.calls[0].options, undefined)
})

test('catalog prices show per-unit facts, without inventing a missing price', () => {
  assert.equal(api.priceLabel(null), 'Цена пока недоступна')
  assert.equal(api.priceLabel([{ unit_price: 0.02, unit: 'megapixel', currency: 'USD' }]), '0.02 USD / Мпикс')
  assert.equal(api.priceLabel([{ unit_price: 'bad', unit: 'image', currency: 'USD' }]), 'Цена пока недоступна')
  assert.equal(api.priceLabel([{ unit_price: null, unit: 'image', currency: 'USD' }]), 'Цена пока недоступна')
  assert.equal(api.priceLabel([{ unit_price: 0, unit: 'image', currency: 'USD' }]), '0 USD / картинка')
})

test('model families expose only enabled versions and map variants to actual saved ids', () => {
  const rows = [
    { id: 'g26s', family_label: 'GPT Image', version: '2.6', variant: 'sunburst' },
    { id: 'g26f', family_label: 'GPT Image', version: '2.6', variant: 'flare' },
    { id: 'g25s', family_label: 'GPT Image', version: '2.5', variant: 'sunburst' },
    { id: 'nano3', family_label: 'Nano Banana', version: '3', variant: 'default' }
  ]
  const options = api.modelSelectors(rows, 'g26f')
  assert.deepEqual(Array.from(options.families, row => row.label), ['GPT Image', 'Nano Banana'])
  assert.deepEqual(Array.from(options.versions, row => row.label), ['2.6', '2.5'])
  assert.deepEqual(Array.from(options.variants, row => row.label), ['Sunburst', 'Flare'])
  assert.deepEqual(Array.from(options.variants, row => row.value), ['g26s', 'g26f'])
  assert.equal(api.chooseModel(rows, 'g26s', 'GPT Image', '2.5'), 'g25s')
  assert.equal(api.chooseModel(rows, 'g26f', 'Nano Banana'), 'nano3')
  assert.equal(api.chooseModel(rows, 'g26f', 'GPT Image', '2.0'), null)
  const filtered = api.quickModels({ catalog: rows, enabled_ids: ['nano3'] }, 'g26f')
  const retained = api.modelSelectors(filtered, 'g26f')
  assert.deepEqual(Array.from(retained.versions, row => row.label), ['2.6'])
  assert.match(retained.variants[0].label, /выбрана ранее/)
})

test('known fields, values and errors are Russian; unfamiliar English is explicitly original', () => {
  assert.equal(api.russianLabel('guidance_scale'), 'Точность следования описанию')
  assert.equal(api.russianLabel('xhigh'), 'Очень высокое')
  assert.equal(api.russianLabel('low'), 'Низкое')
  assert.equal(api.russianLabel('adapter_not_verified'), 'Подключение этой модели ещё не проверено.')
  assert.equal(api.russianLabel('new_unknown_field'), 'Оригинал: new unknown field')
  assert.equal(api.russianLabel('New English description'), 'Оригинал: New English description')
  assert.equal(api.russianLabel('Русское описание'), 'Русское описание')
  assert.equal(api.qualityLabel({ quality_options: [{ value: 'low', label: 'Low' }] }, 'low'), 'Низкое')
})

test('a verified saved quality alias remains editable without adding all legacy choices', () => {
  const model = { ...catalog[0], quality_options: [{ value: 'low', label: 'Low' }, { value: 'medium', label: 'Medium' }],
    quality_aliases: { fast: 'low', balanced: 'medium' } }
  assert.deepEqual(Array.from(api.qualityChoices(model, 'low'), row => row.value), ['low', 'medium'])
  assert.deepEqual(Array.from(api.qualityChoices(model, 'fast'), row => row.value), ['low', 'medium', 'fast'])
  assert.equal(api.qualityLabel(model, 'fast'), 'Низкое · сохранено ранее')
  assert.equal(api.validateValues(values, [model]).quality, 'fast')
  assert.throws(() => api.validateValues({ ...values, quality: 'unknown' }, [model]), error => error.code === 'invalid_model')
  assert.throws(() => api.validateValues(values, [{ ...model, quality_aliases: { fast: 'unknown' } }]), error => error.code === 'invalid_model')
})

test('per-image and request estimate amounts use explicit USD data, never null-as-zero', () => {
  assert.equal(api.estimateLabel({ estimated_usd: 0.04, currency: 'USD' }), '≈ $0,04')
  assert.equal(api.estimateLabel({ estimated_usd: 0, currency: 'USD' }), '≈ $0')
  for (const preview of [null, {}, { estimated_usd: null, currency: 'USD' },
    { estimated_usd: '', currency: 'USD' }, { estimated_usd: -1, currency: 'USD' },
    { estimated_usd: 0.04, currency: 'other' }]) assert.equal(api.estimateLabel(preview), 'Цена недоступна')
})

test('pixel-area tiers remain available with unknown exact dimensions and use backend quality labels', () => {
  const tierSize = { width: null, height: null, label: '8K (площадь)' }
  const tier = [{ ...catalog[0], id: 'nano-test', resolution_kind: 'pixel_area_tier', quality_steps: undefined,
    quality_options: [{ value: 'fast', label: 'Минимальное' }, { value: 'high', label: 'Высокое' }],
    image_sizes: { '16:9': { '8192': tierSize, auto: { width: null, height: null, label: '1K (площадь)' }, max: tierSize } } }]
  const draft = { ...values, model: 'nano-test', aspect_ratio: '16:9', resolution: 8192 }
  assert.equal(api.imageSize(draft, tier), tierSize)
  assert.deepEqual(Array.from(api.availableResolutions(draft, tier)), ['auto', 8192, 'max'])
  assert.equal(api.resolutionLabel(draft, tier), '8K (площадь)')
  assert.equal(api.resolutionLabel({ ...draft, resolution: 'max' }, tier), 'Максимум · 8K (площадь)')
  assert.equal(api.resolutionLabel({ ...draft, resolution: 'auto' }, tier), 'Авто (по запросу; минимум 1K (площадь))')
  assert.equal(api.validateValues(draft, tier).resolution, 8192)
  assert.deepEqual(Array.from(api.modelQualities(tier[0])), ['fast', 'high'])
  assert.equal(api.qualityLabel(tier[0], 'fast'), 'Минимальное')
  const missingLabel = [{ ...tier[0], image_sizes: { '16:9': { '8192': { width: null, height: null } } } }]
  assert.equal(api.imageSize(draft, missingLabel), null)
  assert.equal(api.imageSize({ ...values }, [{ ...catalog[0], image_sizes: { square: { '1024': tierSize } } }]), null)
})

test('compact toolbar trigger opens a native portaled popover with bounded scrolling', () => {
  const changes = []
  const tree = api.FalPopover({ open: true, onOpenChange: value => changes.push(value), disabled: false,
    title: 'FAL · model · settings', children: 'controls' })
  assert.equal(tree.type, sandbox.Popover)
  assert.equal(tree.props.open, true)
  const [trigger, content] = tree.props.children
  assert.equal(trigger.type, sandbox.PopoverTrigger)
  assert.equal(trigger.props.asChild, true)
  const button = trigger.props.children[0]
  assert.equal(button.props.children[0], 'FAL')
  assert.equal(button.props.title, 'FAL · model · settings')
  const noKey = api.FalPopover({active:true,title:'FAL · Эконом · Нет ключа'})
  assert.equal(noKey.props.children[0].props.children[0].props.children[0], 'FAL !')
  assert.equal(button.props['aria-label'], 'Параметры изображений FAL')
  assert.equal(content.type, sandbox.PopoverContent)
  assert.equal(content.props.side, 'top')
  assert.equal(content.props.align, 'end')
  assert.equal(content.props.style.overflowY, 'auto')
  assert.match(content.props.style.maxHeight, /available-height/)
  const close = content.props.children[0].props.children[0].props.children[1]
  close.props.onClick()
  tree.props.onOpenChange(false) // native Escape / outside interaction contract
  assert.deepEqual(changes, [false, false])
  assert.equal(api.FalPopover({ open: false, onOpenChange() {}, disabled: true }).props.children[0]
    .props.children[0].props.disabled, true)
})

test('key settings opens the native agent plugin form in the selected profile', () => {
  for (const profile of ['work', { profile: 'work', connectionId: 'local' }]) {
    const url = new URL(api.nativeSettingsHref(profile), 'https://hermes.invalid')
    assert.equal(url.pathname, '/settings')
    assert.equal(url.searchParams.get('tab'), 'plugins')
    assert.equal(url.searchParams.get('agent'), 'fal-safe')
    assert.equal(url.searchParams.get('profile'), 'work')
    assert.equal(url.searchParams.has('plugin'), false)
  }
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

test('focused tiled chat uses its exact registry route, not the active gateway', async () => {
  const f = bridgeFixture()
  f.state.owner = { connectionId: 'computer-b', profile: 'work' }
  f.bridge.state.focusedSessionOwner = { get: () => f.state.owner }
  const expectedRoute = { connectionId: 'computer-b', profile: 'work', targetProfile: 'backend-work', mode: 'remote' }
  f.bridge.profileRoutes = async () => [
    { connectionId: 'computer-a', profile: 'work', targetProfile: 'wrong-machine' }, expectedRoute
  ]
  f.bridge.request = () => { throw Error('active gateway must not be used') }
  f.bridge.requestProfile = async (route, method, params, timeout, options) => {
    f.calls.push({ route, method, params, options })
    return method === 'runtime.describe' ? { capabilities: ['plugin-rpc-v1'] } : snapshot('chat-a')
  }
  const client = api.createSessionClient(f.bridge, f.epoch)
  const scope = client.capture()
  await client.load(scope)
  await client.mutate(scope, 'set', { scope: 'chat', values, session_id: 'spoofed' })
  assert.equal(f.calls.length, 3)
  for (const call of f.calls) assert.deepEqual(JSON.parse(JSON.stringify(call.route)), expectedRoute)
  assert.equal(f.calls[2].params.session_id, 'chat-a')
  assert.equal(f.calls[2].options.spawnPriority, 'foreground')
})

test('legacy active-gateway fallback refuses a different or ambiguous chat owner', async () => {
  const f = bridgeFixture()
  f.state.owner = { connectionId: 'computer-b', profile: 'default' }
  f.bridge.state.focusedSessionOwner = { get: () => f.state.owner }
  const client = api.createSessionClient(f.bridge, f.epoch)
  await assert.rejects(client.load(client.capture()), error => error.code === 'route_unavailable')
  f.state.owner = { connectionId: 'computer-a', profile: 'different' }
  await assert.rejects(client.mutate(client.capture(), 'reset'), error => error.code === 'route_unavailable')
  f.state.owner = null
  await assert.rejects(client.load(client.capture()), error => error.code === 'route_unavailable')
  assert.equal(f.calls.length, 0)
})

test('route lookup cannot send a mutation after focused owner changes or chat starts responding', async () => {
  for (const change of ['owner', 'busy']) {
    const f = bridgeFixture()
    f.state.owner = { connectionId: 'computer-a', profile: 'default' }
    f.bridge.state.focusedSessionOwner = { get: () => f.state.owner }
    f.bridge.profileRoutes = async () => {
      if (change === 'owner') f.state.owner = { connectionId: 'computer-b', profile: 'default' }
      else f.state.busy = { 'chat-a': true }
      return [{ connectionId: 'computer-a', profile: 'default', targetProfile: 'default' }]
    }
    f.bridge.requestProfile = async () => { f.calls.push('should not dispatch') }
    const client = api.createSessionClient(f.bridge, f.epoch)
    await assert.rejects(client.mutate(client.capture(), 'reset'), error => error.code === (change === 'busy' ? 'busy' : 'stale'))
    assert.equal(f.calls.length, 0)
  }
})

test('missing or duplicate registry routes fail closed without an active-gateway fallback', async () => {
  for (const duplicate of [false, true]) {
    const f = bridgeFixture()
    const row = { connectionId: 'computer-a', profile: 'default', targetProfile: 'default' }
    f.bridge.profileRoutes = async () => duplicate ? [row, row] : []
    f.bridge.requestProfile = async () => { f.calls.push('should not dispatch') }
    const client = api.createSessionClient(f.bridge, f.epoch)
    await assert.rejects(client.load(client.capture()), error => error.code === 'route_unavailable')
    assert.equal(f.calls.length, 0)
  }
})

test('central settings route is the active profile and does not inherit another focused chat owner', async () => {
  const f = bridgeFixture()
  f.bridge.state.focusedSessionOwner = { get: () => ({ connectionId: 'computer-b', profile: 'other' }) }
  const row = { connectionId: 'computer-a', profile: 'default', targetProfile: 'default' }
  f.bridge.profileRoutes = async () => [row]
  f.bridge.request = () => { throw Error('active fallback must not be used when registry exists') }
  f.bridge.requestProfile = async (route, method, params) => {
    f.calls.push({ route, method, params })
    return method === 'runtime.describe' ? { capabilities: ['plugin-rpc-v1'] } : { models: [], enabled_ids: [] }
  }
  const client = api.createCatalogClient(f.bridge, f.epoch)
  await client.load(client.capture())
  assert.equal(f.calls.length, 2)
  for (const call of f.calls) assert.deepEqual(JSON.parse(JSON.stringify(call.route)), row)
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

test('legacy saved ratio values remain unchanged and show explicit proportions', () => {
  for (const [value, label] of [['square', '1:1'], ['landscape', '3:2'], ['portrait', '2:3']]) {
    const saved = { ...values, aspect_ratio: value }
    assert.equal(api.validateValues(saved, catalog).aspect_ratio, value)
    assert.equal(api.ratioLabel(saved, catalog), label)
  }
  for (const value of ['4:3', '3:4', '16:9', '9:16', '21:9', '9:21']) {
    const saved = { ...values, aspect_ratio: value, resolution: value.includes('21') ? 1536 : 1024 }
    assert.equal(api.validateValues(saved, catalog).aspect_ratio, value)
    assert.equal(api.ratioLabel(saved, catalog), value)
  }
})

test('UI uses server dimensions, not a locally recomputed ratio or long side', () => {
  const scoped = [{ ...catalog[0], image_sizes: { square: { '1024': { width: 1008, height: 1008 } } } }]
  assert.equal(api.imageSize(values, scoped).width, 1008)
  assert.equal(api.resolutionLabel(values, scoped), '1008 × 1008 пикс.')
  const wide = { ...values, model: 'fal-ai/flux-2', aspect_ratio: '21:9' }
  assert.deepEqual(Array.from(api.availableResolutions(wide, catalog)), ['auto', 1536, 2048, 'max'])
  assert.equal(api.imageSize({ ...wide, resolution: 1536 }, catalog).height, 656)
  assert.equal(api.imageSize({ ...wide, resolution: 512 }, catalog), null)
  assert.throws(() => api.validateValues({ ...wide, resolution: 512 }, catalog), error => error.code === 'invalid_values')
})

test('per-model image count cannot promise four when the backend supports fewer', () => {
  const scoped = [{ ...catalog[0], max_images: 2 }]
  assert.deepEqual(Array.from(api.availableCounts(values, scoped)), [1, 2])
  assert.equal(api.validateValues({ ...values, num_images: 2 }, scoped).num_images, 2)
  assert.throws(() => api.validateValues({ ...values, num_images: 3 }, scoped), error => error.code === 'invalid_values')
  assert.deepEqual(Array.from(api.availableCounts(values, [{ ...catalog[0], max_images: undefined }])), [])
})

test('auto and maximum are persisted as modes with backend-confirmed fallback sizes', () => {
  assert.equal(api.validateValues({ ...values, resolution: 'auto' }, catalog).resolution, 'auto')
  assert.equal(api.validateValues({ ...values, resolution: 'max' }, catalog).resolution, 'max')
  assert.equal(api.resolutionLabel({ ...values, resolution: 'auto' }, catalog), 'Авто (по запросу; минимум 512 × 512)')
  assert.equal(api.resolutionLabel({ ...values, resolution: 'max' }, catalog), 'Максимум (2048 пикс.) · 2048 × 2048')
  assert.throws(() => api.validateValues({ ...values, resolution: 8192 }, catalog), error => error.code === 'invalid_values')
})

test('formats follow the selected model and missing metadata does not invent capabilities', () => {
  const scoped = [{ ...catalog[0], output_formats: ['png', 'jpeg'] }]
  assert.deepEqual(Array.from(api.availableFormats(values, scoped)), ['png', 'jpeg'])
  assert.throws(() => api.validateValues({ ...values, output_format: 'webp' }, scoped), error => error.code === 'invalid_values')
  const missing = [{ id: values.model, quality_steps: { fast: 4 } }]
  assert.equal(api.imageSize(values, missing), null)
  assert.deepEqual(Array.from(api.availableResolutions(values, missing)), [])
  assert.deepEqual(Array.from(api.availableRatios(values, missing)), [])
  assert.deepEqual(Array.from(api.availableFormats(values, missing)), [])
  assert.throws(() => api.validateValues(values, missing), error => error.code === 'invalid_values')
})

test('UI contains no API key storage or direct generation request', () => {
  // Error-code translations such as api_key_missing are safe labels, not key access.
  assert.equal(/localStorage|sessionStorage|FAL_KEY|\bapi_key\b|Authorization/.test(original), false)
  assert.equal(/queue\.fal\.run|fal\.run\//.test(original), false)
})

test('composer persists opt-in, respects busy state and clears stale blue on chat change', async () => {
  const local = { ...sandbox, setTimeout, clearTimeout }
  const fixture = bridgeFixture()
  local.host = fixture.bridge
  local.gatewayActivationEpoch = local.useGatewayActivationEpoch = fixture.epoch
  const states = [], refs = [], effects = []
  let i, j, mounted = false, mode = 'chat'
  local.useValue = atom => atom?.get()
  local.useState = initial => {
    const k = i++
    if (!(k in states)) states[k] = initial
    return [states[k], v => { states[k] = typeof v === 'function' ? v(states[k]) : v }]
  }
  local.useRef = init => refs[j++] ??= {current:init}
  local.useEffect = cb => { if (!mounted) effects.push(cb) }
  fixture.bridge.request = async (method,params) => {
    if (method === 'runtime.describe') return {capabilities:['plugin-rpc-v1']}
    if (method.endsWith('settings.set')) {
      assert.equal(params.scope,'chat')
      assert.equal(params.session_id,'chat-a')
      if(params.stack) assert.equal(params.stack,'economy')
      mode=params.stack?'fal':params.image_source
    }
    return {...snapshot('chat-a'), image_source:mode}
  }
  vm.runInNewContext(transformed,local)
  const render = () => { i=0;j=0;return local.testApi.FalPanel().props }
  const control = (p,key) => p.children[0].props.children.flat(Infinity).find(x=>x?.props?.key===key)?.props
  const source = p => control(p,'tiers').children[0].props
  const first=render()
  mounted=true
  effects.forEach(cb=>cb())
  await new Promise(resolve=>setImmediate(resolve))
  first.onOpenChange(true)
  assert.equal(render().active,false)
  assert.equal(source(render())['aria-pressed'],false)
  assert.equal(control(render(),'source'),undefined)
  assert.equal(control(render(),'fields'),undefined)
  await source(render()).onClick()
  assert.equal(render().active,true)
  fixture.state.busy['chat-a']=true
  assert.equal(source(render()).disabled,true)
  fixture.state.busy['chat-a']=false
  await control(render(),'off').onClick()
  assert.equal(render().active,false)
  await source(render()).onClick()
  fixture.state.session='chat-b'
  assert.equal(render().active,false)
})

test('stack limits use scoped writes with the previous values',async()=>{
  const f=bridgeFixture()
  f.catalog=api.createCatalogClient(f.bridge,f.epoch)
  const scope=f.catalog.capture()
  const stacks={economy:['x'],standard:['y'],pro:['z']}
  const previous={economy:.03,standard:.1,pro:.5}
  const limits={...previous,economy:.04}
  f.bridge.request=async(method,params)=>{
    assert.equal(method,'plugin.fal-safe.catalog.set')
    assert.deepEqual(params.limits,limits)
    assert.deepEqual(params.prior_limits,previous)
    return {models:[],enabled_ids:[],stacks,limits}
  }
  assert.equal((await f.catalog.stacks(scope,stacks,stacks,limits,previous)).limits.economy,.04)
})

test('studio binds gallery and budget to the active chat', async () => {
  const f = bridgeFixture()
  f.bridge.profileRoutes = async () => [{connectionId:'computer-a',profile:'default',targetProfile:'default'}]
  f.bridge.requestProfile = async (route, method, params) => {
    assert.equal(method,'plugin.fal-safe.studio')
    assert.equal(params.session_id,'chat-a')
    return {session_id:'other-chat', items:[]}
  }
  const client=api.createSessionClient(f.bridge,f.epoch)
  const scope=client.capture()
  await assert.rejects(client.studio(scope,{action:'list',session_id:'spoof'}),e=>e.code==='invalid_snapshot')
  f.state.session='chat-b'
  await assert.rejects(client.studio(scope,{action:'options',cap:0}),e=>e.code==='stale')
})

test('multiplex invalid_params permits only the scoped read probe', async () => {
  const f=bridgeFixture()
  f.bridge.request=async method=>{
    f.calls.push(method)
    if (method==='runtime.describe') throw {code:4001,data:{reason:'invalid_params'}}
    return method.endsWith('catalog.get')?{models:[],enabled_ids:[]}:snapshot('chat-a')
  }
  for(const client of [api.createSessionClient(f.bridge,f.epoch),api.createCatalogClient(f.bridge,f.epoch)]) {
    await client.load(client.capture())
  }
  assert.deepEqual(f.calls,['runtime.describe','plugin.fal-safe.settings.get','runtime.describe','plugin.fal-safe.catalog.get'])
})

test('gateway permission failure never triggers a compatibility probe', async () => {
  const f=bridgeFixture()
  f.bridge.request=async method=>{
    f.calls.push(method)
    throw {code:4001,data:{reason:'denied'}}
  }
  const client=api.createSessionClient(f.bridge,f.epoch)
  await assert.rejects(client.load(client.capture()),e=>e.data.reason==='denied')
  assert.deepEqual(f.calls,['runtime.describe'])
})

test('sets separate generation, photo editing and mask support without fallback',()=>{
  const models=[{id:'a',photo_set:'economy'}, {id:'b',editing:true,photo_set:'economy'},
    {id:'c',photo_set:'pro',editing:true,supports_mask:true}]
  assert.deepEqual(api.photoChoices(models,'economy','edit').map(m=>m.id),['b'])
  assert.deepEqual(api.photoChoices(models,'economy','mask'),[])
  assert.deepEqual(api.photoChoices(models,'pro','mask').map(m=>m.id),['c'])
})

test('specialist unit tariff is visible before expanding details', () => {
  const tariffs={rates:{tool:[{unit_price:0.012,unit:'image',currency:'USD'}]}}
  const card=api.RateCard({tariffs,id:'tool',special:true})
  const visible=card.props.children.find(row=>row?.type==='span')
  assert.match(visible.props.children.join(''),/0[.]012 USD/)
  const missing=api.RateCard({tariffs,id:'missing',special:true})
  assert.match(missing.props.children.find(row=>row?.type==='span').props.children.join(''),/недоступна/)
})

test('prices follow model presets including intermediate sizes and unit fallback',()=>{
  const tariffs={rates:{x:[{currency:'USD',unit:'units',unit_price:0.0675}]},
    examples:{x:{1:{create:.02},1.5:{create:.03},2:{create:.04}}}}
  const show=()=>JSON.stringify(api.RateCard({tariffs,id:'x'}))
  assert.match(show(),/1536 × 1536/)
  assert.match(show(),/Максимальный квадрат в плагине · 2048 × 2048/)
  assert.doesNotMatch(show(),/4096 × 4096/)
  tariffs.examples.x[1]={create:null,create_reason:'Нет оценки'}
  assert.match(show(),/0.0675 USD/)
  assert.match(show(),/Нет оценки/)
  tariffs.examples.x[8]={create:.072}
  assert.match(show(),/8192 × 8192/)
})

test('Auto is fixed, all five sets can be named and saved with a model',()=>{
  const prior=sandbox.useState, state=[]
  let index=0, saved
  sandbox.useState=v=>{const i=index++; if(!(i in state))state[i]=v;return [state[i],x=>{state[i]=x}]}
  const keys=['auto','custom1','custom2','custom3','custom4','custom5']
  const map=f=>Object.fromEntries(keys.map((k,i)=>[k,f(i)]))
  const menu={names:map(i=>i?'Набор '+i:'Авто'),groups:map(i=>i?[]:['test']),limits:map(()=>.1)}
  const all=n=>!n||typeof n!=='object'?[]:[n,...(n.props?.children||[]).flat(Infinity).flatMap(all)]
  function render(){index=0;return all(api.StackEditor({snapshot:{menu,choices:[{id:'test',label:'A'}]},onSave:(...args)=>{saved=args}}))}
  const input=type=>render().find(n=>n.props.type===type)
  try {
    assert.equal(input('checkbox'),undefined)
    assert.ok(render().some(n=>n.type==='table'))
    for(let i=1;i<=5;i++){
      render().find(n=>n.props.children.includes('Набор '+i+' · 0')).props.onClick()
      render().find(n=>n.props.maxLength===32).props.onChange({target:{value:'Фото '+i}})
      input('checkbox').props.onChange()
    }
    const save=render().find(n=>n.props.children.includes('Сохранить наборы'))
    assert.ok(!save.props.disabled)
    save.props.onClick()
    assert.equal(saved[2].custom5,'Фото 5')
    assert.ok(keys.every(k=>saved[0][k][0]==='test'))
  }finally{sandbox.useState=prior}
})
