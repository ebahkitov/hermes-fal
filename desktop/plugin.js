import React, { useEffect, useRef, useState } from 'react'
import {
  host, COMPOSER_AREAS, useValue, pluginSettingsHref, gatewayActivationEpoch, useGatewayActivationEpoch,
  Button, Input, Select, SelectContent, SelectItem, SelectTrigger, SelectValue
} from '@hermes/plugin-sdk'

const h = React.createElement
const PLUGIN = 'fal-safe'
const QUALITY_LABELS = { fast: 'Быстро', balanced: 'Сбалансированно', high: 'Высокое' }
const RESOLUTIONS = [512, 768, 1024, 1152, 1536, 2048]
const SETTING_KEYS = ['model', 'quality', 'resolution', 'aspect_ratio', 'num_images', 'output_format', 'max_estimate_usd']

function fault(code) {
  const error = new Error(code)
  error.code = code
  return error
}

// Every request is bound to the exact chat AND connection shown when it started.
// A route switch may finish a save on the old route, but can never publish it in
// another chat's controls or start a follow-up mutation there.
function createSessionClient(bridge, epoch) {
  const read = atom => atom && typeof atom.get === 'function' ? atom.get() : null
  const capture = () => ({
    session: read(bridge.state.focusedSessionId),
    profile: read(bridge.state.focusedSessionProfile),
    connection: read(bridge.state.connectionId),
    epoch: epoch()
  })
  const current = scope => {
    const now = capture()
    return !!scope.session && scope.session === now.session && scope.profile === now.profile &&
      scope.connection === now.connection && scope.epoch === now.epoch
  }
  const busy = scope => !!(read(bridge.state.busyBySession) || {})[scope.session]
  const assertCurrent = scope => { if (!current(scope)) throw fault('stale') }
  const unpack = (result, scope) => {
    assertCurrent(scope)
    if (!result || typeof result !== 'object' || result.session_id !== scope.session ||
        !result.settings || !result.defaults || !Array.isArray(result.catalog) ||
        !['granted', 'required'].includes(result.consent)) throw fault('invalid_snapshot')
    return result
  }
  return {
    capture, current, busy,
    async load(scope) {
      assertCurrent(scope)
      const runtime = await bridge.request('runtime.describe', {})
      assertCurrent(scope)
      if (!Array.isArray(runtime?.capabilities) || !runtime.capabilities.includes('plugin-rpc-v1')) {
        throw fault('unsupported_host')
      }
      return unpack(await bridge.request(`plugin.${PLUGIN}.settings.get`, { session_id: scope.session }), scope)
    },
    async mutate(scope, method, params = {}) {
      assertCurrent(scope)
      if (busy(scope)) throw fault('busy')
      const result = await bridge.request(`plugin.${PLUGIN}.settings.${method}`, {
        ...params, session_id: scope.session
      })
      return unpack(result, scope)
    }
  }
}

const api = createSessionClient(host, gatewayActivationEpoch)

function modelQualities(model) {
  const declared = Array.isArray(model?.qualities) ? model.qualities : Object.keys(model?.quality_steps || {})
  return declared.filter(q => q in QUALITY_LABELS)
}

function availableResolutions(settings, catalog) {
  const model = catalog.find(item => item.id === settings?.model)
  const minimum = Number(model?.min_resolution_non_square || (model?.id === 'fal-ai/flux-2' ? 768 : 512))
  return settings?.aspect_ratio === 'square' ? RESOLUTIONS : RESOLUTIONS.filter(value => value >= minimum)
}

function valuesFrom(settings) {
  return Object.fromEntries(SETTING_KEYS.map(key => [key, settings[key]]))
}

function equalSettings(a, b) {
  return !!a && !!b && SETTING_KEYS.every(key => String(a[key]) === String(b[key]))
}

function validateValues(draft, catalog) {
  const values = valuesFrom(draft)
  values.resolution = Number(values.resolution)
  values.num_images = Number(values.num_images)
  values.max_estimate_usd = Number(values.max_estimate_usd)
  const model = catalog.find(item => item.id === values.model)
  if (!model || !modelQualities(model).includes(values.quality)) throw fault('invalid_model')
  if (!availableResolutions(values, catalog).includes(values.resolution) || ![1, 2, 3, 4].includes(values.num_images) ||
      !['square', 'landscape', 'portrait'].includes(values.aspect_ratio) ||
      !['png', 'jpeg', 'webp'].includes(values.output_format)) throw fault('invalid_values')
  if (!Number.isFinite(values.max_estimate_usd) || values.max_estimate_usd < 0.001 ||
      values.max_estimate_usd > 10) throw fault('invalid_budget')
  return values
}

function friendlyError(error, writing = false) {
  if (error?.code === 'unsupported_host') return 'Обновите Hermes: эта версия не поддерживает настройки плагина для чата.'
  if (error?.code === 'invalid_budget') return 'Укажите порог оценки от 0,001 до 10 долларов.'
  if (error?.code === 'invalid_model') return 'Выберите доступную модель и качество.'
  if (error?.code === 'invalid_values') return 'Проверьте выбранные параметры изображения.'
  if (error?.code === 'busy') return 'Дождитесь завершения текущего ответа, чтобы изменить параметры.'
  return writing
    ? 'Не удалось подтвердить сохранение. Обновите панель и проверьте параметры перед повтором.'
    : 'Не удалось загрузить параметры FAL. Проверьте, что плагин включён у этого агента, и обновите панель.'
}

function Choice({ label, value, options, disabled, onChange }) {
  return h('label', { style: { display: 'flex', flexDirection: 'column', gap: 5, minWidth: 0 } },
    h('span', { style: { color: 'var(--ui-text-secondary)', fontSize: 12 } }, label),
    h(Select, { value: String(value ?? ''), disabled, onValueChange: onChange },
      h(SelectTrigger, { 'aria-label': label, style: { width: '100%', minWidth: 0 } }, h(SelectValue, { placeholder: 'Выберите' })),
      h(SelectContent, {}, options.map(option => h(SelectItem, { key: String(option.value), value: String(option.value) }, option.label)))))
}

function FalPanel() {
  const sessionId = useValue(host.state.focusedSessionId)
  const profile = useValue(host.state.focusedSessionProfile)
  const gateway = useValue(host.state.gateway)
  const connection = useValue(host.state.connectionId)
  const busyMap = useValue(host.state.busyBySession)
  const activationEpoch = useGatewayActivationEpoch()
  const [expanded, setExpanded] = useState(false)
  const [snapshot, setSnapshot] = useState(null)
  const [draft, setDraft] = useState(null)
  const [loading, setLoading] = useState(false)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [refresh, setRefresh] = useState(0)
  const sequence = useRef(0)
  const lock = useRef(false)
  const loadedScope = useRef(null)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; sequence.current += 1 }
  }, [])

  useEffect(() => {
    const ticket = ++sequence.current
    const scope = api.capture()
    loadedScope.current = null
    lock.current = false
    setSnapshot(null)
    setDraft(null)
    setPending(false)
    setError('')
    setMessage('')
    if (!sessionId) { setLoading(false); return }
    setLoading(true)
    api.load(scope).then(result => {
      if (!alive.current || ticket !== sequence.current || !api.current(scope)) return
      loadedScope.current = scope
      setSnapshot(result)
      setDraft(valuesFrom(result.settings))
    }).catch(problem => {
      if (alive.current && ticket === sequence.current && api.current(scope) && problem?.code !== 'stale') {
        setError(friendlyError(problem))
      }
    }).finally(() => {
      if (alive.current && ticket === sequence.current && api.current(scope)) setLoading(false)
    })
    return () => { if (sequence.current === ticket) sequence.current += 1 }
  }, [sessionId, profile, connection, gateway, activationEpoch, refresh])

  const busy = !!busyMap?.[sessionId]
  const scopeReady = !!loadedScope.current && api.current(loadedScope.current)
  const disabled = !scopeReady || !snapshot || !draft || loading || pending || busy
  const dirty = !equalSettings(draft, snapshot?.settings)
  const catalog = Array.isArray(snapshot?.catalog) ? snapshot.catalog : []
  const selectedModel = catalog.find(model => model.id === draft?.model)

  const change = (key, value) => {
    if (disabled || !api.current(loadedScope.current)) return
    setDraft(previous => {
      const next = { ...previous, [key]: value }
      if (key === 'model') {
        const qualities = modelQualities(catalog.find(model => model.id === value))
        if (!qualities.includes(next.quality)) next.quality = qualities[0] || ''
      }
      const resolutions = availableResolutions(next, catalog)
      if (!resolutions.includes(Number(next.resolution))) next.resolution = resolutions[0]
      return next
    })
    setMessage('')
    setError('')
  }

  const act = async (method, scopeName) => {
    const scope = loadedScope.current
    if (!scope || !api.current(scope) || lock.current || disabled) return
    const ticket = ++sequence.current
    lock.current = true
    setPending(true)
    setError('')
    setMessage('')
    try {
      const params = method === 'set' ? { scope: scopeName, values: validateValues(draft, catalog) } : {}
      const result = await api.mutate(scope, method, params)
      if (!alive.current || ticket !== sequence.current || !api.current(scope)) return
      setSnapshot(result)
      setDraft(valuesFrom(result.settings))
      setMessage(method === 'reset' ? 'Используются общие параметры.' : method === 'revoke'
        ? 'Разрешение отозвано. Перед запуском потребуется подтверждение.'
        : scopeName === 'defaults' ? 'Общие параметры сохранены.' : 'Параметры этого чата сохранены.')
    } catch (problem) {
      if (alive.current && ticket === sequence.current && api.current(scope) && problem?.code !== 'stale') {
        setError(friendlyError(problem, true))
      }
    } finally {
      if (alive.current && ticket === sequence.current && api.current(scope)) {
        lock.current = false
        setPending(false)
      }
    }
  }

  const openSettings = () => {
    const scope = api.capture()
    const url = new URL(pluginSettingsHref(PLUGIN, PLUGIN), 'https://hermes.invalid')
    if (scope.profile) url.searchParams.set('agent', scope.profile)
    host.navigate(url.pathname + url.search)
  }
  const title = !sessionId ? 'FAL · откройте чат' : loading ? 'FAL · загрузка параметров…'
    : draft ? `FAL · ${selectedModel?.display || draft.model} · ${QUALITY_LABELS[draft.quality] || 'качество'} · ${draft.resolution} · ${draft.num_images}${dirty ? ' · не сохранено' : ''}`
    : 'FAL · параметры изображений'
  const controls = []
  if (draft && snapshot) {
    controls.push(h('div', { key: 'fields', style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12 } },
      h(Choice, { label: 'Модель FAL', value: draft.model, disabled, onChange: value => change('model', value),
        options: catalog.map(model => ({ value: model.id, label: model.display || model.id })) }),
      h(Choice, { label: 'Качество', value: draft.quality, disabled, onChange: value => change('quality', value),
        options: modelQualities(selectedModel).map(value => ({ value, label: QUALITY_LABELS[value] })) }),
      h(Choice, { label: 'Разрешение', value: draft.resolution, disabled, onChange: value => change('resolution', Number(value)),
        options: availableResolutions(draft, catalog).map(value => ({ value, label: `${value} пикс. по длинной стороне` })) }),
      h(Choice, { label: 'Пропорции', value: draft.aspect_ratio, disabled, onChange: value => change('aspect_ratio', value),
        options: [{ value: 'square', label: 'Квадрат' }, { value: 'landscape', label: 'Горизонтально' }, { value: 'portrait', label: 'Вертикально' }] }),
      h(Choice, { label: 'Количество изображений', value: draft.num_images, disabled, onChange: value => change('num_images', Number(value)),
        options: [1, 2, 3, 4].map(value => ({ value, label: String(value) })) }),
      h(Choice, { label: 'Формат', value: draft.output_format, disabled, onChange: value => change('output_format', value),
        options: [{ value: 'png', label: 'PNG' }, { value: 'jpeg', label: 'JPEG' }, { value: 'webp', label: 'WebP' }] }),
      h('label', { style: { display: 'flex', flexDirection: 'column', gap: 5 } },
        h('span', { style: { color: 'var(--ui-text-secondary)', fontSize: 12 } }, 'Порог оценки за запрос, $'),
        h(Input, { type: 'number', min: 0.001, max: 10, step: 0.001, value: draft.max_estimate_usd ?? '', disabled,
          'aria-label': 'Порог оценки за запрос, $', onChange: event => change('max_estimate_usd', event.target.value) }))
    ))
    controls.push(h('div', { key: 'actions', style: { display: 'flex', flexWrap: 'wrap', gap: 8 } },
      h(Button, { type: 'button', size: 'sm', disabled: disabled || !dirty, onClick: () => act('set', 'chat') }, pending ? 'Сохранение…' : 'Сохранить только этот чат'),
      h(Button, { type: 'button', size: 'sm', variant: 'outline', disabled, onClick: () => act('reset') }, 'Сбросить к общим'),
      h(Button, { type: 'button', size: 'sm', variant: 'outline', disabled: disabled || equalSettings(draft, snapshot.defaults), onClick: () => act('set', 'defaults') }, 'Сохранить как общие')
    ))
    controls.push(h('div', { key: 'consent', style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, color: 'var(--ui-text-secondary)', fontSize: 12 } },
      h('span', {}, snapshot.consent === 'granted' ? 'Разрешение для этого чата получено.' : 'Перед запуском потребуется подтверждение расходов.'),
      snapshot.consent === 'granted' ? h(Button, { type: 'button', size: 'sm', variant: 'text', disabled, onClick: () => act('revoke') }, 'Отозвать разрешение') : null
    ))
  }
  return h('section', { 'aria-label': 'Параметры изображений FAL', style: { width: '100%', minWidth: 0, color: 'var(--ui-text-primary)', fontSize: 12 } },
    h(Button, { type: 'button', variant: 'ghost', size: 'sm', disabled: !sessionId,
      'aria-expanded': expanded, onClick: () => setExpanded(value => !value),
      style: { maxWidth: '100%', height: 'auto', minHeight: 28, whiteSpace: 'normal', textAlign: 'left', justifyContent: 'flex-start' } }, `${expanded ? '▾' : '▸'} ${title}`),
    expanded && sessionId ? h('div', { style: { display: 'flex', flexDirection: 'column', gap: 12, padding: '12px 4px 6px', borderTop: '1px solid var(--ui-stroke-secondary)' } },
      h('div', { style: { color: 'var(--ui-text-secondary)' } }, 'Настройки активного чата. Фильтр безопасности всегда включён.'),
      busy ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Чат отвечает. Параметры можно изменить после завершения.') : null,
      loading ? h('p', { role: 'status', style: { margin: 0 } }, 'Загружаем параметры…') : null,
      snapshot && !snapshot.key_configured ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Добавьте ключ FAL в настройках, чтобы создавать изображения.') : null,
      ...controls,
      error ? h('p', { role: 'alert', style: { margin: 0, color: 'var(--ui-text-primary)' } }, error) : null,
      message ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, message) : null,
      h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' } },
        h(Button, { type: 'button', size: 'sm', variant: 'text', onClick: openSettings }, 'Ключ и настройки'),
        h(Button, { type: 'button', size: 'sm', variant: 'text', disabled: loading || pending, onClick: () => setRefresh(value => value + 1) }, 'Обновить'),
        dirty ? h('span', { style: { color: 'var(--ui-text-tertiary)' } }, 'Изменения ещё не сохранены.') : null
      )
    ) : null
  )
}

export default {
  id: PLUGIN,
  name: 'FAL — изображения',
  defaultEnabled: false,
  register(ctx) {
    ctx.register({ id: 'composer-controls', area: COMPOSER_AREAS.bottom, order: 70, render: () => h(FalPanel) })
  }
}
