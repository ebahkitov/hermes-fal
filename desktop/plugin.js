import React, { useEffect, useRef, useState } from 'react'
import {
  host, COMPOSER_AREAS, useValue, pluginSettingsHref, gatewayActivationEpoch, useGatewayActivationEpoch,
  Button, Input, Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
  Popover, PopoverTrigger, PopoverContent, SETTINGS_PLUGINS_AREA
} from '@hermes/plugin-sdk'

const h = React.createElement
const PLUGIN = 'fal-safe'
const QUALITY_LABELS = { fast: 'Быстро', balanced: 'Сбалансированно', high: 'Высокое' }
const LEGACY_RATIO_LABELS = { square: '1:1', landscape: '3:2', portrait: '2:3' }
const SETTING_KEYS = ['model', 'quality', 'resolution', 'aspect_ratio', 'num_images', 'output_format', 'max_estimate_usd']
const RU_LABELS = {
  model: 'Модель', quality: 'Качество', resolution: 'Разрешение', aspect_ratio: 'Пропорции',
  num_images: 'Картинок за один запрос', output_format: 'Формат', max_estimate_usd: 'Порог оценки за запрос, $',
  prompt: 'Описание', negative_prompt: 'Что исключить', seed: 'Начальное число', image_size: 'Размер изображения',
  image_urls: 'Изображения-примеры', image_url: 'Изображение-пример', mask_url: 'Маска',
  guidance_scale: 'Точность следования описанию', num_inference_steps: 'Шаги обработки',
  strength: 'Сила изменения', image_strength: 'Сила изменения изображения',
  enable_safety_checker: 'Фильтр безопасности', safety_tolerance: 'Чувствительность фильтра безопасности',
  enable_prompt_expansion: 'Дополнять описание', sync_mode: 'Дождаться результата',
  background: 'Фон', moderation: 'Проверка безопасности', input_fidelity: 'Точность сохранения оригинала',
  fast: 'Быстро', balanced: 'Сбалансированно', low: 'Низкое', medium: 'Среднее', high: 'Высокое',
  xhigh: 'Очень высокое', max: 'Максимум', auto: 'Авто', minimal: 'Минимальное', minimum: 'Минимум',
  default: 'Основной', standard: 'Стандартное', hd: 'Высокая чёткость',
  png: 'PNG', jpeg: 'JPEG', jpg: 'JPEG', webp: 'WebP',
  transparent: 'Прозрачный', opaque: 'Непрозрачный', solid: 'Сплошной',
  true: 'Да', false: 'Нет', none: 'Нет', enabled: 'Включено', disabled: 'Выключено',
  square: '1:1', landscape: '3:2', portrait: '2:3',
  image: 'картинка', images: 'картинки', megapixel: 'Мпикс', megapixels: 'Мпикс',
  adapter_not_verified: 'Подключение этой модели ещё не проверено.',
  generation_estimate_not_supported: 'Нет надёжной оценки генерации; модель пока недоступна.',
  model_contract_unavailable: 'Не удалось получить описание параметров модели; запуск пока недоступен.',
  model_contract_incompatible: 'Параметры модели изменились; требуется проверка подключения.',
  model_contract_not_verified: 'Параметры этой модели ещё не проверены.',
  unsupported_model: 'Эта модель пока не поддерживается.', invalid_settings: 'Проверьте параметры.',
  invalid_values: 'Проверьте значения параметров.', invalid_resolution: 'Выбранный размер не поддерживается.',
  unsupported_resolution: 'Выбранный размер не поддерживается.', unsupported_quality: 'Такое качество недоступно для модели.',
  unsupported_format: 'Этот формат недоступен для модели.', key_missing: 'Добавьте ключ FAL в настройках.',
  api_key_missing: 'Добавьте ключ FAL в настройках.', pricing_unavailable: 'Цена временно недоступна.',
  catalog_unavailable: 'Каталог временно недоступен.', schema_unavailable: 'Описание параметров временно недоступно.',
  minimum_settings: 'Минимальные настройки', 'minimum settings': 'Минимальные настройки',
  'minimal settings': 'Минимальные настройки', 'low settings': 'Минимальные настройки'
}

function russianLabel(value) {
  const text = String(value ?? '').trim()
  if (!text) return ''
  if (RU_LABELS[text.toLowerCase()]) return RU_LABELS[text.toLowerCase()]
  if (/[а-яё]/i.test(text) || !/[a-z]/i.test(text)) return text
  return `Оригинал: ${text.replace(/_/g, ' ')}`
}

function familyName(model) { return model?.family_label || model?.display || model?.family || model?.id || '' }
function versionKey(model) { return model?.version ? String(model.version) : '__unversioned__' }
function variantName(model) {
  const variant = model?.variant
  if (variant === 'sunburst') return 'Sunburst'
  if (variant === 'flare') return 'Flare'
  return !variant || variant === 'default' ? 'Основной' : variant
}
function modelSelectors(rows, selectedId) {
  const selected = rows.find(row => row.id === selectedId)
  const family = familyName(selected)
  const version = versionKey(selected)
  const familyRows = rows.filter(row => familyName(row) === family)
  const variants = familyRows.filter(row => versionKey(row) === version)
  const unique = (items, value, label) => [...new Map(items.map(item => [value(item), { value: value(item), label: label(item) }])).values()]
  return {
    family, version,
    families: unique(rows, familyName, row => familyName(row)),
    versions: unique(familyRows, versionKey, row => row.version ? String(row.version) : 'Основная').map(option => {
      const members = familyRows.filter(row => versionKey(row) === option.value)
      const disabled = members.every(row => row.catalog_available === false)
      return { ...option, disabled, reason: disabled ? russianLabel(members[0]?.catalog_reason || 'adapter_not_verified') : '' }
    }),
    variants: variants.map(row => ({ value: row.id, label: `${variantName(row)}${row.previouslySelected ? ' · выбрана ранее' : ''}`,
      disabled: row.catalog_available === false, reason: row.catalog_available === false ? russianLabel(row.catalog_reason || 'adapter_not_verified') : '' }))
  }
}
function chooseModel(rows, selectedId, family, version) {
  const selected = rows.find(row => row.id === selectedId)
  let matches = rows.filter(row => familyName(row) === family && row.catalog_available !== false)
  if (version !== undefined) matches = matches.filter(row => versionKey(row) === version)
  return matches.find(row => row.id === selectedId)?.id ||
    matches.find(row => versionKey(row) === versionKey(selected) && row.variant === selected?.variant)?.id ||
    matches.find(row => row.variant === selected?.variant)?.id || matches[0]?.id || null
}

function fault(code) {
  const error = new Error(code)
  error.code = code
  return error
}

// Every request is bound to the exact chat AND connection shown when it started.
// A route switch may finish a save on the old route, but can never publish it in
// another chat's controls or start a follow-up mutation there.
async function requestScoped(bridge, scope, method, params, current) {
  const check = () => { if (!current(scope)) throw fault('stale') }
  check()
  if (!scope.profile || !scope.connection || scope.ownerAmbiguous) throw fault('route_unavailable')
  if (typeof bridge.requestProfile === 'function' && typeof bridge.profileRoutes === 'function') {
    const routes = await bridge.profileRoutes()
    check()
    const matches = Array.isArray(routes) ? routes.filter(route => route?.connectionId === scope.connection &&
      route.profile === scope.profile && typeof route.targetProfile === 'string' && route.targetProfile.trim()) : []
    if (matches.length !== 1) throw fault('route_unavailable')
    const { connectionId, profile, targetProfile, mode } = matches[0]
    const route = { connectionId, profile, targetProfile, ...(mode ? { mode } : {}) }
    check()
    const writing = !['runtime.describe', `plugin.${PLUGIN}.settings.get`, `plugin.${PLUGIN}.settings.preview`, `plugin.${PLUGIN}.catalog.get`, `plugin.${PLUGIN}.billing.get`].includes(method)
    return writing ? bridge.requestProfile(route, method, params, undefined, { spawnPriority: 'foreground' })
      : bridge.requestProfile(route, method, params)
  }
  // Old single-host SDKs have only an active gateway. Never use it for another owner.
  if (bridge.state.profile?.get() !== scope.profile || bridge.state.connectionId?.get() !== scope.connection) {
    throw fault('route_unavailable')
  }
  check()
  return bridge.request(method, params)
}

// Some multiplex gateways reject the empty runtime.describe parameters.
// Only that specific refusal allows probing the scoped, read-only plugin method.
// A successful describe without plugin-rpc-v1 remains an explicit refusal.
async function checkPluginRpc(bridge, scope, current) {
  let runtime
  try {
    runtime = await requestScoped(bridge, scope, 'runtime.describe', {}, current)
  } catch (problem) {
    if (!current(scope)) throw fault('stale')
    if (Number(problem?.code) === 4001 && problem?.data?.reason === 'invalid_params') return
    throw problem
  }
  if (!current(scope)) throw fault('stale')
  if (!Array.isArray(runtime?.capabilities) || !runtime.capabilities.includes('plugin-rpc-v1')) {
    throw fault('unsupported_host')
  }
}

function createSessionClient(bridge, epoch) {
  const read = atom => atom && typeof atom.get === 'function' ? atom.get() : null
  const capture = () => {
    const hasOwner = !!bridge.state.focusedSessionOwner
    const owner = read(bridge.state.focusedSessionOwner)
    return {
      session: read(bridge.state.focusedSessionId),
      profile: hasOwner ? owner?.profile : read(bridge.state.focusedSessionProfile),
      connection: hasOwner ? owner?.connectionId : read(bridge.state.connectionId),
      ownerAmbiguous: hasOwner && (!owner?.profile || !owner?.connectionId), epoch: epoch()
    }
  }
  const current = scope => {
    const now = capture()
    return !!scope.session && scope.session === now.session && scope.profile === now.profile &&
      scope.connection === now.connection && scope.ownerAmbiguous === now.ownerAmbiguous && scope.epoch === now.epoch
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
    async studio(scope, params) {
      assertCurrent(scope)
      const result = await requestScoped(bridge, scope, `plugin.${PLUGIN}.studio`, {...params, session_id:scope.session}, current)
      assertCurrent(scope)
      if (!result || result.session_id !== scope.session) throw fault('invalid_snapshot')
      return result
    },
    async preview(scope, values) {
      assertCurrent(scope)
      const result = await requestScoped(bridge, scope, `plugin.${PLUGIN}.settings.preview`, { session_id: scope.session, values }, current)
      assertCurrent(scope)
      if (!result || result.session_id !== scope.session) throw fault('invalid_snapshot')
      return result
    },
    async load(scope) {
      assertCurrent(scope)
      await checkPluginRpc(bridge, scope, current)
      return unpack(await requestScoped(bridge, scope, `plugin.${PLUGIN}.settings.get`, { session_id: scope.session }, current), scope)
    },
    async mutate(scope, method, params = {}) {
      assertCurrent(scope)
      if (busy(scope)) throw fault('busy')
      const result = await requestScoped(bridge, scope, `plugin.${PLUGIN}.settings.${method}`, {
        ...params, session_id: scope.session
      }, candidate => {
        if (busy(candidate)) throw fault('busy')
        return current(candidate)
      })
      return unpack(result, scope)
    }
  }
}

const api = createSessionClient(host, gatewayActivationEpoch)

function createCatalogClient(bridge, epoch) {
  const capture = () => ({ profile: bridge.state.profile?.get(), connection: bridge.state.connectionId?.get(), epoch: epoch() })
  const current = scope => {
    const now = capture()
    return !!scope && scope.profile === now.profile && scope.connection === now.connection && scope.epoch === now.epoch
  }
  const check = scope => { if (!current(scope)) throw fault('stale') }
  const unpack = (result, scope) => {
    check(scope)
    if (!result || !Array.isArray(result.models) || !Array.isArray(result.enabled_ids)) throw fault('invalid_snapshot')
    return result
  }
  return {
    capture, current,
    async billing(scope) {
      check(scope)
      const result = await requestScoped(bridge, scope, `plugin.${PLUGIN}.billing.get`, {}, current)
      check(scope)
      if (!result || typeof result.status !== 'string') throw fault('invalid_snapshot')
      return result
    },
    async load(scope, refresh = false) {
      check(scope)
      await checkPluginRpc(bridge, scope, current)
      return unpack(await requestScoped(bridge, scope, `plugin.${PLUGIN}.catalog.get`, { refresh: !!refresh }, current), scope)
    },
    async save(scope, enabledIds, models, retainedIds = []) {
      check(scope)
      const allowed = new Set(models.filter(model => model.supported === true).map(model => model.id))
      // Existing favorites survive temporary contract outages. This cannot enable a new unchecked model.
      for (const id of retainedIds) allowed.add(id)
      if (!Array.isArray(enabledIds) || enabledIds.some(id => !allowed.has(id))) throw fault('invalid_snapshot')
      return unpack(await requestScoped(bridge, scope, `plugin.${PLUGIN}.catalog.set`, { enabled_ids: [...new Set(enabledIds)] }, current), scope)
    }
  }
}
const catalogApi = createCatalogClient(host, gatewayActivationEpoch)

function quickModels(snapshot, selectedId) {
  const enabled = new Set(Array.isArray(snapshot?.enabled_ids) ? snapshot.enabled_ids : [])
  return (snapshot?.catalog || []).filter(model => enabled.has(model.id) || model.id === selectedId)
    .map(model => ({ ...model, previouslySelected: model.id === selectedId && !enabled.has(model.id) }))
}

function familyModels(snapshot, selectedId) {
  const favorites = quickModels(snapshot, selectedId)
  const families = new Set(favorites.map(familyName))
  const enabled = new Set(snapshot?.enabled_ids || [])
  return (snapshot?.catalog || []).filter(row => families.has(familyName(row)) || row.id === selectedId)
    .map(row => ({ ...row, previouslySelected: row.id === selectedId && !enabled.has(row.id) }))
}

function createDraftPreview(client, { clear, pending, result }, schedule = setTimeout, cancel = clearTimeout) {
  let nonce = 0, timer = null
  const stop = () => { nonce += 1; if (timer !== null) cancel(timer); timer = null }
  return {
    stop,
    update(scope, values) {
      stop()
      const ownNonce = nonce
      const copy = { ...values }
      const signature = JSON.stringify(copy)
      clear()
      pending(true)
      timer = schedule(async () => {
        timer = null
        try {
          const answer = await client.preview(scope, copy)
          if (nonce === ownNonce && client.current(scope)) result({ signature, ...answer })
        } catch {
          if (nonce === ownNonce && client.current(scope)) result({ signature, price_preview: null, price_error: 'price_preview_unavailable' })
        } finally {
          if (nonce === ownNonce && client.current(scope)) pending(false)
        }
      }, 500)
    }
  }
}

function priceLabel(prices) {
  if (!Array.isArray(prices) || !prices.length) return 'Цена пока недоступна'
  const labels = prices.filter(price => price?.unit_price !== null && price?.unit_price !== undefined && price?.unit_price !== '' &&
    Number.isFinite(Number(price.unit_price)) && Number(price.unit_price) >= 0 && price.unit && price.currency)
    .map(price => `${Number(price.unit_price)} ${price.currency} / ${russianLabel(price.unit)}`)
  return labels.length ? labels.join(' · ') : 'Цена пока недоступна'
}

function estimateLabel(preview) {
  const amount = preview?.estimated_usd
  if (amount === null || amount === undefined || amount === '' || !Number.isFinite(Number(amount)) || Number(amount) < 0 || preview?.currency !== 'USD') return 'Цена недоступна'
  return `≈ $${Number(amount).toLocaleString('ru-RU', { maximumFractionDigits: 6 })}`
}

function billingView(value) {
  const unavailable = { label: 'Подтверждённые списания недоступны.', amount: null }
  const countsValid = Number.isInteger(value?.matched_count) && Number.isInteger(value?.requested_count) &&
    value.matched_count > 0 && value.requested_count >= value.matched_count
  const amount = input => typeof input === 'string' && input.length <= 100 &&
    /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(input) && Number.isFinite(Number(input)) && Number(input) >= 0
    ? `$${input.replace('.', ',')}` : null
  if (value?.status === 'ok' && value.currency === 'USD' && countsValid && value.matched_count === value.requested_count) {
    const total = amount(value.cost_total)
    return total ? { label: 'Подтверждённые списания', amount: total } : unavailable
  }
  if (value?.status === 'partial' && value.currency === 'USD') {
    const known = countsValid ? amount(value.known_cost_total) : null
    return { label: 'Подтверждена только часть списаний; это не итоговая сумма.', amount: known,
      detail: countsValid ? `Найдены данные для ${value.matched_count} из ${value.requested_count} запросов.` : 'Полные данные пока недоступны.' }
  }
  const labels = {
    not_configured: 'Добавьте ключ биллинга в защищённых настройках.',
    permission_denied: 'Нет разрешения на чтение биллинга (403). Проверьте права ключа.',
    authentication_failed: 'Ключ биллинга не прошёл проверку. Обновите его в защищённых настройках.',
    not_yet_rated: 'Списания ещё не рассчитаны или не появились в биллинге. Проверьте позже.',
    no_requests: 'Нет запросов этого плагина для проверки списаний.',
    rate_limited: 'Сервис временно ограничил частоту проверок. Повторите позже.',
    unavailable: 'Биллинг временно недоступен. Повторите проверку позже.',
    invalid_configuration: 'Проверьте ключ биллинга в защищённых настройках.',
    invalid_response: 'Не удалось подтвердить данные о списаниях. Повторите проверку позже.'
  }
  return { label: labels[value?.status] || unavailable.label, amount: null }
}

function modelQualities(model) {
  if (Array.isArray(model?.quality_options)) return model.quality_options
    .filter(option => typeof option?.value === 'string' && typeof option.label === 'string' && option.label)
    .map(option => option.value)
  const declared = Array.isArray(model?.qualities) ? model.qualities : Object.keys(model?.quality_steps || {})
  return declared.filter(q => q in QUALITY_LABELS)
}

function qualityLabel(model, value) {
  const alias = model?.quality_aliases?.[value]
  if (!modelQualities(model).includes(value) && typeof alias === 'string' && modelQualities(model).includes(alias)) {
    const label = model?.quality_options?.find(option => option.value === alias)?.label || QUALITY_LABELS[alias] || alias
    return `${russianLabel(label)} · сохранено ранее`
  }
  return russianLabel(model?.quality_options?.find(option => option.value === value)?.label || QUALITY_LABELS[value] || value)
}

function qualityChoices(model, current) {
  const values = modelQualities(model)
  const alias = model?.quality_aliases?.[current]
  if (!values.includes(current) && typeof alias === 'string' && values.includes(alias)) values.push(current)
  return values.map(value => ({ value, label: qualityLabel(model, value) }))
}

function availableResolutions(settings, catalog) {
  const model = catalog.find(item => item.id === settings?.model)
  const sizes = model?.image_sizes?.[settings?.aspect_ratio]
  if (!sizes || typeof sizes !== 'object') return []
  return Object.keys(sizes).map(value => value === 'auto' || value === 'max' ? value : Number(value))
    .filter(value => (value === 'auto' || value === 'max' || (Number.isInteger(value) && value > 0)) &&
      !!imageSize({ ...settings, resolution: value }, catalog))
    .sort((a, b) => a === b ? 0 : a === 'auto' || b === 'max' ? -1 : b === 'auto' || a === 'max' ? 1 : a - b)
}

function imageSize(settings, catalog) {
  const model = catalog.find(item => item.id === settings?.model)
  const size = model?.image_sizes?.[settings?.aspect_ratio]?.[String(settings?.resolution)]
  if (model?.resolution_kind === 'pixel_area_tier' && typeof size?.label === 'string' && size.label) return size
  return size && Number.isInteger(size.width) && size.width > 0 &&
    Number.isInteger(size.height) && size.height > 0 ? size : null
}

function availableRatios(settings, catalog) {
  const model = catalog.find(item => item.id === settings?.model)
  if (!Array.isArray(model?.aspect_ratios)) return []
  return model.aspect_ratios.filter(item => typeof item?.value === 'string' &&
    typeof item.label === 'string' && item.label &&
    availableResolutions({ ...settings, aspect_ratio: item.value }, catalog).length > 0)
}

function availableCounts(settings, catalog) {
  const maximum = catalog.find(item => item.id === settings?.model)?.max_images
  if (!Number.isInteger(maximum) || maximum < 1) return []
  return Array.from({ length: Math.min(maximum, 4) }, (_, index) => index + 1)
}

function availableFormats(settings, catalog) {
  const formats = catalog.find(item => item.id === settings?.model)?.output_formats
  return Array.isArray(formats) ? formats.filter(value => ['png', 'jpeg', 'webp'].includes(value)) : []
}

function resolutionLabel(settings, catalog) {
  const size = imageSize(settings, catalog)
  if (!size) return 'Размеры не загружены'
  const model = catalog.find(item => item.id === settings?.model)
  if (model?.resolution_kind === 'pixel_area_tier') {
    if (settings.resolution === 'auto') return `Авто (по запросу; минимум ${size.label})`
    if (settings.resolution === 'max') return `Максимум · ${size.label}`
    return size.label
  }
  if (settings.resolution === 'auto') return `Авто (по запросу; минимум ${size.width} × ${size.height})`
  if (settings.resolution === 'max') return `Максимум (${Math.max(size.width, size.height)} пикс.) · ${size.width} × ${size.height}`
  return `${size.width} × ${size.height} пикс.`
}

function ratioLabel(settings, catalog) {
  return availableRatios(settings, catalog).find(item => item.value === settings?.aspect_ratio)?.label ||
    LEGACY_RATIO_LABELS[settings?.aspect_ratio] || settings?.aspect_ratio || 'пропорции'
}

function valuesFrom(settings) {
  return Object.fromEntries(SETTING_KEYS.map(key => [key, settings[key]]))
}

function equalSettings(a, b) {
  return !!a && !!b && SETTING_KEYS.every(key => String(a[key]) === String(b[key]))
}

function validateValues(draft, catalog) {
  const values = valuesFrom(draft)
  if (values.resolution !== 'auto' && values.resolution !== 'max') values.resolution = Number(values.resolution)
  values.num_images = Number(values.num_images)
  values.max_estimate_usd = Number(values.max_estimate_usd)
  const model = catalog.find(item => item.id === values.model)
  if (!model || !qualityChoices(model, values.quality).some(option => option.value === values.quality)) throw fault('invalid_model')
  if (!availableResolutions(values, catalog).includes(values.resolution) ||
      !availableCounts(values, catalog).includes(values.num_images) ||
      !availableRatios(values, catalog).some(item => item.value === values.aspect_ratio) ||
      !availableFormats(values, catalog).includes(values.output_format)) throw fault('invalid_values')
  if (!Number.isFinite(values.max_estimate_usd) || values.max_estimate_usd < 0.001 ||
      values.max_estimate_usd > 10) throw fault('invalid_budget')
  return values
}

function friendlyError(error, writing = false) {
  if (error?.code === 'route_unavailable') return 'Не удалось однозначно определить агента этого чата. Откройте нужный чат или подключение и обновите панель.'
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
      h(SelectContent, {}, options.map(option => h(SelectItem, { key: String(option.value), value: String(option.value), disabled: !!option.disabled, title: option.reason || undefined },
        h('span', {}, option.label), option.reason ? h('span', { style: { display: 'block', fontSize: 11, whiteSpace: 'normal' } }, option.reason) : null)))))
}

function FalPopover({ active = false, open, onOpenChange, disabled, title, children }) {
  return h(Popover, { open, onOpenChange },
    h(PopoverTrigger, { asChild: true },
      h(Button, { type: 'button', variant: 'ghost', size: 'sm', disabled,
        title, 'aria-label': 'Параметры изображений FAL',
        'aria-pressed': active,
        style: { flexShrink: 0, minWidth: 36, height: 28, padding: '0 7px', fontWeight: 600, borderRadius: 7,
          color: active ? '#ffffff' : 'var(--ui-text-secondary, #71717a)',
          backgroundColor: active ? '#1d4ed8' : 'rgba(128,128,128,0.12)',
          boxShadow: active ? '0 0 0 2px rgba(37,99,235,0.18)' : 'none' } }, 'FAL')),
    h(PopoverContent, { side: 'top', align: 'end', sideOffset: 12, collisionPadding: 16,
      'aria-label': 'Параметры изображений FAL',
      style: { width: 'min(540px, calc(100vw - 32px))', maxHeight: 'min(70dvh, var(--radix-popover-content-available-height))',
        overflowY: 'auto', overscrollBehavior: 'contain', padding: 14, fontSize: 12 } },
      h('div', { style: { display: 'flex', flexDirection: 'column', gap: 12, minWidth: 0 } },
        h('div', { style: { display: 'flex', gap: 12, alignItems: 'flex-start', justifyContent: 'space-between' } },
          h('strong', { style: { minWidth: 0, overflowWrap: 'anywhere' } }, title),
          h(Button, { type: 'button', variant: 'ghost', size: 'sm', 'aria-label': 'Закрыть параметры FAL',
            onClick: () => onOpenChange(false), style: { flexShrink: 0 } }, '×')),
        children)))
}

function nativeSettingsHref(profile) {
  const url = new URL(pluginSettingsHref(PLUGIN), 'https://hermes.invalid')
  url.searchParams.delete('plugin')
  url.searchParams.delete('ppage')
  url.searchParams.set('agent', PLUGIN)
  const profileName = typeof profile === 'object' ? profile?.profile : profile
  if (typeof profileName === 'string' && profileName) url.searchParams.set('profile', profileName)
  return url.pathname + url.search
}

const studioRow = { display: 'flex', flexWrap: 'wrap', gap: 7, alignItems: 'center' }
const studioStack = { display:'grid', gap:10, minWidth:0, paddingBlock:8 }
function studioButton(label, fn, disabled = false) {
  return h('button', { type:'button', onClick:fn, disabled, style:{ border:'1px solid currentColor',
    borderRadius:8, padding:'5px 9px', background:'transparent', color:'inherit', cursor:disabled?'default':'pointer' } }, label)
}

const nativeTitles={
  num_layers:'Количество слоёв',upscale_factor:'Кратность увеличения',sharpen:'Резкость',model:'Алгоритм Topaz',
  denoise:'Удаление шума',autoprompt:'Автопромпт',face_enhancement:'Улучшить лица',subject_detection:'Объект',
  face_enhancement_creativity:'Изменение лица',detail:'Детализация',texture:'Текстура',creativity:'Креативность',
  crop_to_fill:'Заполнить кадр',enhancement_strength:'Интенсивность',face_enhancement_strength:'Обработка лица',
  fix_compression:'Удаление артефактов',strength:'Сила',style:'Стиль',style_preset:'Стилевой пресет',
  rendering_speed:'Скорость',image_size:'Геометрия',num_images:'Результатов',
  seed:'Seed · повторяемость',guidance_scale:'Сила следования запросу',num_inference_steps:'Шаги генерации',
  acceleration:'Ускорение',use_turbo:'Турборежим',enable_prompt_expansion:'Дополнение запроса',
  enable_web_search:'Поиск в интернете',enable_image_search:'Поиск изображений',
  background:'Фон',output_compression:'Сжатие JPEG / WebP',output_format:'Дополнительный формат',
  svg_model:'Модель векторизации SVG',frame_count:'Кадры GIF',frame_duration_ms:'Время кадра GIF, мс',
  reasoning_effort:'Глубина рассуждения',thinking_level:'Глубина анализа',watermark:'Водяной знак модели',
  enhance_prompt_mode:'Улучшение запроса',temperature:'Температура',top_p:'Top P',max_output_tokens:'Предел токенов'
}
function NativeControls({scope,model,disabled}) {
  const [edit,setEdit]=useState(false)
  const [fields,setFields]=useState(null)
  const [values,setValues]=useState({})
  const [busy,setBusy]=useState(false)
  const [status,setStatus]=useState('')
  const [special,setSpecial]=useState('')
  const endpoint=special || (edit?model.edit_endpoint:model.id)
  const serial=useRef(0)
  const read=async save=>{
    const stamp=++serial.current
    setBusy(true);setStatus('')
    try{
      const data=await api.studio(scope,{action:save?'save_controls':'controls',endpoint,...(save?{values}:{})})
      if(serial.current!==stamp||!api.current(scope))return
      setFields(data.fields);setValues(data.values)
      if(save)setStatus('Сохранено в этом чате для выбранной операции.')
    }catch{if(serial.current===stamp)setStatus('Не удалось применить параметры. Проверьте диапазоны и доступность модели.')}
    finally{if(serial.current===stamp)setBusy(false)}
  }
  useEffect(()=>{
    setFields(null);setValues({});void read(false)
    return ()=>{serial.current++}
  },[endpoint])
  const field=(k,f)=>{
    if(!nativeTitles[k])return h('small',{key:k},k==='system_prompt'?'Инструкцию по стилю передайте в чате.':'Негативный промпт укажите в чате.')
    const list=f.type==='boolean'?['true','false']:f.enum
    const update=e=>{
      const v=e.target.value
      setStatus('Изменения не сохранены.')
      setValues(prev=>{
        const next={...prev}
        if(v==='')delete next[k]
        else next[k]=f.type==='boolean'?v==='true':list?v:Number(v)
        return next
      })
    }
    const props={value:values[k]??'',disabled:disabled||busy,onChange:update,style:{padding:6,maxWidth:'100%',minWidth:0}}
    return h('label',{key:k,style:studioStack},nativeTitles[k],
      list?h('select',props,h('option',{value:''},'По умолчанию'),...list.map(v=>h('option',{key:v,value:v},
        ({true:'Вкл.',false:'Выкл.',transparent:'Прозрачный',opaque:'Непрозрачный',auto:'Авто'})[v]||v))):
        h('input',{...props,type:'number',step:f.type==='integer'?1:'any',min:f.minimum??0,max:f.maximum??2147483647,placeholder:'По умолчанию'}))
  }
  return h('details',{style:studioStack},h('summary',{style:{cursor:'pointer',fontWeight:600}},'Инструменты модели · '+model.display),
    h('div',{style:studioStack},
      h('select',{'aria-label':'Специализированный инструмент',disabled:busy,value:special,onChange:e=>setSpecial(e.target.value)},
        ...[['','Текущая модель'],['fal-ai/qwen-image-layered','Qwen · разделение на слои'],
          ['fal-ai/topaz/upscale/image','Topaz · увеличение и ретушь'],
          ['fal-ai/flux-2-pro','FLUX.2 Pro'],['fal-ai/flux-2-pro/edit','FLUX.2 Pro · правка'],
          ['fal-ai/flux-2-max','FLUX.2 Max'],['fal-ai/flux-2-max/edit','FLUX.2 Max · правка'],
          ['fal-ai/ideogram/v3','Ideogram · типографика'],['fal-ai/recraft/v3/text-to-image','Recraft · иллюстрации']
        ].map(([v,label])=>h('option',{key:v,value:v},label))),
      special&&h('small',null,'Сохраните параметры и назовите инструмент в чате. Отдельный платный вызов требует подтверждения.'),
      !special&&h('div',{style:studioRow},studioButton('Генерация',()=>setEdit(false),busy||!edit),
        model.edit_endpoint&&studioButton('Редактирование',()=>setEdit(true),busy||edit)),
      !special&&edit&&h('small',null,'Референсов до '+model.max_reference_images+(model.supports_mask?' · маска PNG':'')+
        (model.id.startsWith('openai/gpt-image-2.6/')?' · разметка PNG вместо маски':'')),
      h('small',null,'Сохраните модель в чате перед настройкой. Параметры применяются к следующему запросу и серии. Уточнённая цена появится в подтверждении.'),
      fields&&h('div',{style:{display:'grid',gridTemplateColumns:'repeat(auto-fit,minmax(145px,1fr))',gap:6}},...Object.entries(fields).map(([k,f])=>field(k,f))),
      fields&&h('div',{style:studioRow},studioButton('Применить инструменты',()=>read(true),busy||disabled),
        studioButton('Очистить поля',()=>{setValues({});setStatus('Нажмите «Применить инструменты» для сброса.')},busy||disabled)),
      h('small',{role:'status'},busy?'Загрузка…':status)))
}
function Studio({scope, models, disabled, apply, draft}) {
  const [page,setPage]=useState(null)
  const [offers,setOffers]=useState(null)
  const [connected,setConnected]=useState(false)
  const [pending,setPending]=useState(false)
  const [error,setError]=useState('')
  const [cap,setCap]=useState('')
  const [remember,setRemember]=useState(false)
  const [jobs,setJobs]=useState([])
  const [documentPath,setDocumentPath]=useState('')
  const current=useRef(0)
  useEffect(()=>()=>{current.current++},[])
  const query=async (action,extra={})=>{
    if (pending || disabled || !api.current(scope)) return
    const n=++current.current
    setPending(true)
    setError('')
    try {
      const result=await api.studio(scope,{action,...extra})
      if (n!==current.current || !api.current(scope)) return
      if(action==='pdf'){
        if(result.success)setDocumentPath(result.pdf)
        else setError('Не удалось собрать PDF. Проверьте доступность оригиналов и формат. Повторной генерации не было.')
      }
      else if (action==='compare') {setOffers(result.offers);setConnected(result.configured)}
      else {
        setPage(result)
        setCap(String(result.cap??''))
        setRemember(result.remember)
      }
    } catch { if (n===current.current) setError('Нет ответа от FAL. Проверьте подключение и ключ этого профиля.') }
    finally { if (n===current.current) setPending(false) }
  }
  const locked=pending||disabled
  const select=(id,quality='fast')=>apply({...draft,model:id,quality,num_images:1,resolution:'auto',aspect_ratio:'square',output_format:'png'})
  const presets=[['Экономия',null,'fast'],['Баланс',/klein|flux-2/i,'balanced'],['Фото',/krea|dev|flux-2/i,'high'],
    ['Дизайн',/gpt|seedream|banana|qwen/i,'high'],['Высокое качество',/banana|seedream|flux-2|gpt/i,'high']]
  return h('div',{style:studioStack},
    h('div',{style:studioRow},studioButton('Проверить подключение и цены',()=>query('compare',{ids:models.map(m=>m.id)}),locked),
      studioButton(page?'Скрыть галерею':'Галерея и бюджет',()=>page?setPage(null):query('list'),locked),
      studioButton('Собрать PDF · '+jobs.length,()=>query('pdf',{jobs}),locked||!jobs.length)),
    documentPath && h('div',{style:studioStack},'PDF готов',h('input',{readOnly:true,value:documentPath,onFocus:e=>e.target.select()})),
    pending && h('span',{role:'status'},'Проверяем данные…'),
    error && h('span',{role:'alert'},error),
    offers && h('div',{style:studioStack},
      !connected && h('span',{role:'alert'},'В этом профиле нет ключа FAL. Добавьте его в настройках плагина.'),
      connected && !offers.some(o=>o.price!=null) && h('span',{role:'alert'},'Проверка не прошла. Проверьте ключ, сеть и каталог моделей в настройках.'),
      h('strong',null,'Есть оценка у '+offers.filter(o=>o.price!=null).length+' из '+offers.length+' моделей меню'),
      'Один квадратный PNG, минимальный размер, быстрый режим. Цены с резервом. Выбор меняет черновик, проверьте итоговую цену ниже.',
      h('div',{style:studioRow},...presets.map(([label,pattern,q])=>{
        const row=offers.find(o=>o.price!=null && (!pattern || pattern.test(o.id)) && modelQualities(models.find(m=>m.id===o.id)).includes(q))
        return h('span',{key:label},studioButton(label,()=>select(row.id,q),locked||!row))
      })),
      ...offers.map(o=>h('div',{key:o.id},studioButton(o.name+' · '+(o.price==null?'нет оценки':'$'+o.price),()=>select(o.id),locked||o.price==null))),
      studioButton('Свернуть сравнение',()=>setOffers(null))),
    page && h('div',{style:studioStack},
      h('strong',null,'Этот чат · резервы по UTC'),
      'Сегодня $'+page.today+' · месяц $'+page.month+(page.cap==null?'':' · осталось $'+Math.max(0,page.cap-page.month).toFixed(4)),
      h('label',null,'Порог на месяц, $ ',h('input',{type:'number',step:'0.001',min:0,max:10000,value:cap,placeholder:'Без порога',onChange:e=>setCap(e.target.value)})),
      'Ноль блокирует новые запросы. Учитываются и спорные отправки. Фактический счёт может отличаться.',
      h('label',null,h('input',{type:'checkbox',checked:remember,onChange:e=>setRemember(e.target.checked)}),' Хранить новые промпты локально'),
      studioButton('Сохранить параметры галереи',()=>query('options',{cap:cap===''?null:Number(cap),remember}),locked||Number(cap)<0||Number(cap)>10000),
      h('strong',null,'История · '+page.total),
      ...page.items.map(item=>h('article',{key:item.job,style:studioStack},
        h('div',{style:studioRow},studioButton(item.star?'★':'☆',()=>query('star',{job:item.job,star:!item.star}),locked),item.model),
        !item.video && !['svg','gif'].includes(item.format) && studioButton(jobs.includes(item.job)?'Убрать из PDF · '+(jobs.indexOf(item.job)+1):'В PDF',()=>{
          setDocumentPath('')
          setJobs(prev=>prev.includes(item.job)?prev.filter(j=>j!==item.job):[...prev,item.job])
        },locked),
        item.seed!=null&&h('small',null,'Seed · '+item.seed),
        ...item.urls.map(src=>h('div',{key:src,style:studioStack},
          item.format!=='svg'&&h(item.video?'video':'img',{src,controls:item.video,loading:'lazy',preload:'none',referrerPolicy:'no-referrer',alt:'Результат FAL',style:{width:'100%',maxHeight:220,objectFit:'contain'}}),
          h('div',{style:studioRow},h('a',{href:src,target:'_blank',rel:'noreferrer noopener'},'Открыть оригинал'),
                          item.format==='svg'&&'SVG'))),
        item.prompt && h('small',null,'Для повтора или вариации скопируйте промпт в чат и отправьте новый запрос.'),
        item.prompt && h('textarea',{readOnly:true,value:item.prompt,onFocus:e=>e.target.select()}),
        item.settings && studioButton('Вернуть параметры в черновик',()=>apply({...item.settings,max_estimate_usd:draft.max_estimate_usd}),locked))),
      h('div',{style:studioRow},studioButton('Назад',()=>query('list',{offset:page.offset-12}),locked||!page.offset),
        studioButton('Далее',()=>query('list',{offset:page.offset+12}),locked||page.offset+12>=page.total))),
    h('small',null,'Для видео напишите в чате «Создай видео…». Wan 2.2 · 580p · 16:9 · один ролик с отдельным подтверждением.'))
}

function photoChoices(catalog, tier, use) {
  return catalog.filter(m=>m.photo_set===tier && (use==='draw' || (m.editing && (use==='edit' || m.supports_mask))))
}

function PhotoSets({catalog,draft,disabled,choose}) {
  const active=catalog.find(m=>m.id===draft.model)
  const [tier,setTier]=useState(active?.photo_set || 'economy')
  const [use,setUse]=useState('draw')
  const [count,setCount]=useState(2)
  const rows=photoChoices(catalog,tier,use)
  const first=rows[0]
  return h('section',{style:{...studioStack,border:'1px solid #8794ab55',borderRadius:12,padding:12}},
    h('strong',null,'Фото и иллюстрации'),
    h('div',{style:studioRow},...[['economy','Эконом'],['standard','Средний'],['pro','Топ']].map(([key,title])=>
      h('button',{key,type:'button','aria-pressed':tier===key,disabled,onClick:()=>setTier(key),
        style:{flex:1,border:0,borderRadius:8,padding:9,cursor:'pointer',background:tier===key?'#2563eb':'#8297bd22',
          color:tier===key?'white':'inherit',fontWeight:600}},title))),
    h('select',{'aria-label':'Операция',value:use,onChange:e=>setUse(e.target.value),disabled,style:{padding:6,maxWidth:'100%'}},
      h('option',{value:'draw'},'Иллюстрация'),h('option',{value:'edit'},'Правка по фото'),h('option',{value:'mask'},'Правка с маской')),
    first && h('small',null,'Порог набора до $'+first.suggested_cap+' за запрос. Сохраняется меньший из текущего и предложенного порогов.'),
    ...rows.map(m=>h('button',{type:'button',key:m.id,disabled:disabled||!m.catalog_available,
      onClick:()=>choose(m),style:{display:'flex',flexWrap:'wrap',gap:6,justifyContent:'space-between',padding:9,borderRadius:8,
        background:draft.model===m.id?'#347bff24':'transparent',border:'1px solid #8794ab55',color:'inherit',cursor:'pointer'}},
      h('strong',null,m.display),h('small',null,!m.catalog_available?'Проверьте каталог':m.id===draft.model?'В черновике':m.supports_mask?'Фото и маска':m.editing?'Фото':'Иллюстрации'))),
    !rows.length && h('span',null,'В этом наборе нет совместимой модели. Другой набор можно выбрать вручную.'),
    h('small',null,'Выберите модель и сохраните параметры чата. Набор не меняет избранное. Тариф подтверждается перед отправкой.'),
    use!=='mask' && h('details',null,h('summary',{style:{cursor:'pointer'}},'План серии'),
      h('div',{style:studioStack},
        h('label',null,'Работ ',h('input',{type:'number',min:2,max:12,value:count,onChange:e=>setCount(e.target.value)})),
        Number.isInteger(+count)&&+count>=2&&+count<=12&&rows.some(m=>m.id===draft.model)&&+draft.num_images===1?
          h('span',null,'До $'+(+count*Number(draft.max_estimate_usd)).toFixed(3)+' по локальным порогам. Итоговый резерв появится при подтверждении в чате.'):
          h('span',null,'Выберите модель набора, 2–12 работ и по одному результату на запрос.'),
        h('small',null,use==='edit'?'Прикрепите фотографии к чату. Попросите применить правку к каждой отдельно.':'Перечислите сюжеты в чате и попросите серию отдельных иллюстраций в общем стиле.'))))
}

function FalPanel() {
  const sessionId = useValue(host.state.focusedSessionId)
  const profile = useValue(host.state.focusedSessionProfile)
  const focusedOwner = useValue(host.state.focusedSessionOwner || host.state.focusedSessionProfile)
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
  const [draftPreview, setDraftPreview] = useState(null)
  const [previewLoading, setPreviewLoading] = useState(false)
  const previewController = useRef(null)
  if (!previewController.current) previewController.current = createDraftPreview(api, {
    clear: () => setDraftPreview(null), pending: setPreviewLoading, result: setDraftPreview
  })
  const sequence = useRef(0)
  const lock = useRef(false)
  const loadedScope = useRef(null)
  const alive = useRef(true)
  useEffect(() => {
    alive.current = true
    return () => { alive.current = false; sequence.current += 1 }
  }, [])
  useEffect(() => { setExpanded(false) }, [sessionId, profile, focusedOwner?.profile, focusedOwner?.connectionId, connection, activationEpoch])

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
  }, [sessionId, profile, focusedOwner?.profile, focusedOwner?.connectionId, connection, gateway, activationEpoch, refresh])

  const busy = !!busyMap?.[sessionId]
  const scopeReady = !!loadedScope.current && api.current(loadedScope.current)
  const disabled = !scopeReady || !snapshot || !draft || loading || pending || busy
  const dirty = !equalSettings(draft, snapshot?.settings)
  const catalog = Array.isArray(snapshot?.catalog) ? snapshot.catalog : []
  const selectedModel = catalog.find(model => model.id === draft?.model)
  const menuModels = familyModels(snapshot, draft?.model)
  const selectors = modelSelectors(menuModels, draft?.model)
  const previouslySelected = menuModels.some(model => model.id === draft?.model && model.previouslySelected)
  const selectedSize = imageSize(draft, catalog)
  const ratioChoices = availableRatios(draft, catalog)
  const countChoices = availableCounts(draft, catalog)
  const formatChoices = availableFormats(draft, catalog)
  const completeCapabilities = !!selectedSize && ratioChoices.length > 0 && countChoices.length > 0 && formatChoices.length > 0
  const previewSignature = draft ? JSON.stringify(valuesFrom(draft)) : ''
  const currentPreview = draftPreview?.signature === previewSignature && scopeReady ? draftPreview : null
  useEffect(() => {
    if (!draft || !scopeReady || snapshot?.image_source !== 'fal') {
      previewController.current.stop()
      setDraftPreview(null)
      setPreviewLoading(false)
      return
    }
    previewController.current.update(loadedScope.current, valuesFrom(draft))
    return () => previewController.current.stop()
  }, [draft, sessionId, profile, focusedOwner?.profile, focusedOwner?.connectionId, connection, activationEpoch, scopeReady])

  const change = (key, value) => {
    if (disabled || !api.current(loadedScope.current)) return
    if (key === 'model' && catalog.find(model => model.id === value)?.catalog_available === false) return
    previewController.current.stop()
    setDraftPreview(null)
    setPreviewLoading(true)
    setDraft(previous => {
      const next = { ...previous, [key]: value }
      if (key === 'model') {
        const qualities = modelQualities(catalog.find(model => model.id === value))
        if (!qualities.includes(next.quality)) next.quality = qualities[0] || ''
      }
      const ratios = availableRatios(next, catalog)
      if (!ratios.some(item => item.value === next.aspect_ratio) && ratios.length) next.aspect_ratio = ratios[0].value
      const resolutions = availableResolutions(next, catalog)
      if (!resolutions.includes(next.resolution) && resolutions.length) next.resolution = resolutions[0]
      const counts = availableCounts(next, catalog)
      if (!counts.includes(Number(next.num_images)) && counts.length) next.num_images = counts[counts.length - 1]
      const formats = availableFormats(next, catalog)
      if (!formats.includes(next.output_format) && formats.length) next.output_format = formats[0]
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
      const params = method === 'source' ? { scope: 'chat', image_source: scopeName } : method === 'set' ? { scope: scopeName, values: validateValues(draft, catalog) } : {}
      const result = await api.mutate(scope, method === 'source' ? 'set' : method, params)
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
    setExpanded(false)
    host.navigate(nativeSettingsHref(scope.profile))
  }
  const active = !!sessionId && scopeReady && !loading && snapshot?.image_source === 'fal'
  const title = !sessionId ? 'FAL · откройте чат' : loading ? 'FAL · загрузка параметров…'
    : snapshot?.image_source !== 'fal' ? 'Через чат · Авто' : draft ? `FAL · ${selectedModel?.display || draft.model}${previouslySelected ? ' · выбрана ранее' : ''} · ${qualityLabel(selectedModel, draft.quality) || 'качество'} · ${ratioLabel(draft, catalog)} · ${resolutionLabel(draft, catalog)} · ${draft.num_images} ${Number(draft.num_images) === 1 ? 'картинка' : 'картинки'}${dirty ? ' · не сохранено' : ''}`
    : 'FAL · параметры изображений'
  const controls = []
  if (draft && snapshot) {
    controls.push(h(Choice, { key:'source', label:'Генерация в этом чате', value:snapshot.image_source || 'chat',
      disabled:disabled || dirty || !snapshot.image_source, onChange:value=>act('source',value),
      options:[{value:'chat',label:'Через чат · Авто'},{value:'fal',label:'Через выбранную модель FAL'}] }))
    if (dirty) controls.push(h('small',{key:'savefirst'},'Сохраните изменения перед сменой режима.'))
    if (snapshot.image_source !== 'fal') {
      controls.push(h('p',{key:'note'},'FAL выключен. Сначала используется ChatGPT. Если он недоступен, Hermes выберет другой подключённый генератор с поддержкой задачи. У него может быть свой тариф.'))
    } else {
    if (scopeReady && expanded) controls.push(h(PhotoSets, {
      key:JSON.stringify([sessionId,profile,connection,activationEpoch]), catalog,draft,disabled,
      choose:m=>{
        if (disabled || !api.current(loadedScope.current) || !m.catalog_available) return
        const quality=modelQualities(m).includes('fast')?'fast':modelQualities(m)[0]
        const preset={...draft,model:m.id,quality,num_images:1,resolution:'auto',aspect_ratio:'square',
          output_format:'png',max_estimate_usd:Math.min(Number(draft.max_estimate_usd),m.suggested_cap)}
        try {
          setDraft(validateValues(preset,catalog))
          setError('')
          setMessage('Набор выбран. Проверьте стоимость и сохраните параметры чата.')
        } catch {setError('Проверьте доступные параметры модели и текущий порог.')}
      }
    }))
    if (scopeReady && expanded && selectedModel) controls.push(h(NativeControls,{
      key:JSON.stringify(['native',sessionId,profile,connection,activationEpoch,selectedModel.id]),
      scope:loadedScope.current,model:selectedModel,disabled:disabled||dirty}))
    if (scopeReady && expanded) controls.push(h(Studio, {
      key:JSON.stringify([sessionId,profile,connection,activationEpoch,focusedOwner?.profile,focusedOwner?.connectionId,menuModels.map(m=>m.id)]),
      scope:loadedScope.current, models:menuModels, disabled, draft,
      apply:values=>{
        if (disabled || !api.current(loadedScope.current)) return
        try {
          const checked=validateValues(values,catalog)
          if (!menuModels.some(m=>m.id===checked.model && m.catalog_available!==false)) throw fault('invalid_model')
          setError('')
          setDraft(checked)
          setMessage('Проверьте параметры и сохраните выбор.')
        } catch {setError('Параметры недоступны. Проверьте избранные модели и доступные форматы.')}
      }
    }))
    controls.push(h('div', { key: 'price', style: { display: 'flex', flexDirection: 'column', gap: 4 } },
      h('strong', { role: 'status' }, previewLoading || !currentPreview ? 'Рассчитываем цену выбранных параметров…'
        : `${estimateLabel(currentPreview.price_preview)}${currentPreview.price_preview ? ` за запрос · ${draft.num_images} ${Number(draft.num_images) === 1 ? 'картинка' : 'картинки'}` : ''}`),
      h('span', { style: { color: 'var(--ui-text-secondary)', fontSize: 11 } }, 'Предварительная оценка выбранных параметров; точная проверка — перед запуском. Для «Авто» пока используется минимальный размер.'),
      currentPreview?.price_preview?.note ? h('span', { style: { color: 'var(--ui-text-secondary)', fontSize: 11 } }, russianLabel(currentPreview.price_preview.note)) : null))
    controls.push(h('div', { key: 'fields', style: { display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 12 } },
      h(Choice, { label: 'Модель', value: selectors.family, disabled,
        onChange: value => { const id = chooseModel(menuModels, draft.model, value); if (id) change('model', id) },
        options: selectors.families }),
      selectors.versions.length > 1 || selectedModel?.version ? h(Choice, {
        label: 'Версия', value: selectors.version, disabled,
        onChange: value => { const id = chooseModel(menuModels, draft.model, selectors.family, value); if (id) change('model', id) },
        options: selectors.versions }) : null,
      selectors.variants.length > 1 ? h(Choice, { label: 'Вариант', value: draft.model, disabled,
        onChange: value => change('model', value), options: selectors.variants }) : null,
      h(Choice, { label: 'Качество', value: draft.quality, disabled, onChange: value => change('quality', value),
        options: qualityChoices(selectedModel, draft.quality) }),
      h('div', { style: { display: 'flex', flexDirection: 'column', gap: 5 } },
        h(Choice, { label: 'Разрешение', value: draft.resolution, disabled,
          onChange: value => change('resolution', value === 'auto' || value === 'max' ? value : Number(value)),
          options: availableResolutions(draft, catalog).map(value => ({ value, label: resolutionLabel({ ...draft, resolution: value }, catalog) })) }),
        h('span', { style: { color: 'var(--ui-text-tertiary)', fontSize: 11 } },
          draft.resolution === 'auto'
            ? 'Авто: размер берётся из явного запроса. Без указанного размера — минимум выбранной модели. Неподдерживаемый размер не уменьшается автоматически.'
            : draft.resolution === 'max'
              ? 'Максимум поддерживаемого диапазона плагина. Запрос 8K не уменьшается автоматически.'
              : selectedModel?.resolution_kind === 'pixel_area_tier'
                ? 'Уровень задаёт площадь изображения. Точный размер определяет модель; длинная сторона может быть больше выбранного уровня.'
                : 'Показан размер выбранного варианта в пикселях.'),
        selectedModel?.size_note ? h('span', { style: { color: 'var(--ui-text-tertiary)', fontSize: 11 } }, russianLabel(selectedModel.size_note)) : null
      ),
      h(Choice, { label: 'Пропорции', value: draft.aspect_ratio, disabled, onChange: value => change('aspect_ratio', value),
        options: ratioChoices.map(item => ({ value: item.value, label: item.label })) }),
      h('div', { style: { display: 'flex', flexDirection: 'column', gap: 5 } },
        h(Choice, { label: 'Картинок за один запрос', value: draft.num_images, disabled, onChange: value => change('num_images', Number(value)),
          options: countChoices.map(value => ({ value, label: `${value} ${value === 1 ? 'картинка' : 'картинки'}` })) }),
        h('span', { style: { color: 'var(--ui-text-tertiary)', fontSize: 11 } }, 'Отдельные варианты одной задачи. Стоимость зависит от числа картинок.')
      ),
      h(Choice, { label: 'Формат', value: draft.output_format, disabled, onChange: value => change('output_format', value),
        options: formatChoices.map(value => ({ value, label: value === 'webp' ? 'WebP' : value.toUpperCase() })) }),
      h('label', { style: { display: 'flex', flexDirection: 'column', gap: 5 } },
        h('span', { style: { color: 'var(--ui-text-secondary)', fontSize: 12 } }, 'Порог оценки за запрос, $'),
        h(Input, { type: 'number', min: 0.001, max: 10, step: 0.001, value: draft.max_estimate_usd ?? '', disabled,
          'aria-label': 'Порог оценки за запрос, $', onChange: event => change('max_estimate_usd', event.target.value) }))
    ))
    controls.push(h('div', { key: 'actions', style: { display: 'flex', flexWrap: 'wrap', gap: 8 } },
      h(Button, { type: 'button', size: 'sm', disabled: disabled || !completeCapabilities || !dirty, onClick: () => act('set', 'chat') }, pending ? 'Сохранение…' : 'Сохранить только этот чат'),
      h(Button, { type: 'button', size: 'sm', variant: 'outline', disabled, onClick: () => act('reset') }, 'Сбросить к общим'),
      h(Button, { type: 'button', size: 'sm', variant: 'outline', disabled: disabled || !completeCapabilities || equalSettings(draft, snapshot.defaults), onClick: () => act('set', 'defaults') }, 'Сохранить как общие')
    ))
    controls.push(h('div', { key: 'consent', style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, color: 'var(--ui-text-secondary)', fontSize: 12 } },
      h('span', {}, snapshot.consent === 'granted' ? 'Разрешение для этого чата получено.' : 'Перед запуском потребуется подтверждение расходов.'),
      snapshot.consent === 'granted' ? h(Button, { type: 'button', size: 'sm', variant: 'text', disabled, onClick: () => act('revoke') }, 'Отозвать разрешение') : null
    ))
    }
  }
  return h(FalPopover, { active, open: expanded && !!sessionId, onOpenChange: setExpanded, disabled: !sessionId, title },
    expanded && sessionId ? h(React.Fragment, {},
      active ? h('div', { style: { color: 'var(--ui-text-secondary)' } }, 'Настройки активного чата. Фильтр безопасности FAL включён.') : null,
      active && h('div', { style: { color: 'var(--ui-text-tertiary)', fontSize: 11 } }, 'В быстром меню — избранные семейства. Внутри семейства доступны все проверенные версии; недоступные показаны с пояснением.'),
      busy ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Чат отвечает. Параметры можно изменить после завершения.') : null,
      loading ? h('p', { role: 'status', style: { margin: 0 } }, 'Загружаем параметры…') : null,
      snapshot && snapshot.image_source === 'fal' && !snapshot.key_configured ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Добавьте ключ FAL в настройках, чтобы создавать изображения.') : null,
      draft && snapshot && snapshot.image_source === 'fal' && !completeCapabilities ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Доступные размеры и количество для этой модели ещё не загружены. Обновите панель.') : null,
      ...controls,
      snapshot?.recovery_warning ? h('p', { role: 'alert', style: { margin: 0, color: 'var(--ui-text-primary)' } }, snapshot.recovery_warning) : null,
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

function FalSettingsPage() {
  const profile = useValue(host.state.profile)
  const connection = useValue(host.state.connectionId)
  const gateway = useValue(host.state.gateway)
  const epoch = useGatewayActivationEpoch()
  const [snapshot, setSnapshot] = useState(null)
  const [enabledIds, setEnabledIds] = useState([])
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [billing, setBilling] = useState(null)
  const [billingPending, setBillingPending] = useState(false)
  const billingTicket = useRef(0)
  const billingLock = useRef(false)
  const ticket = useRef(0)
  const lock = useRef(false)
  const loadedScope = useRef(null)
  const load = async (refresh = false) => {
    const scope = catalogApi.capture()
    const ownTicket = ++ticket.current
    lock.current = true
    loadedScope.current = null
    billingTicket.current += 1
    billingLock.current = false
    setBilling(null)
    setBillingPending(false)
    setPending(true)
    setError('')
    setMessage('')
    try {
      const result = await catalogApi.load(scope, refresh)
      if (ownTicket !== ticket.current || !catalogApi.current(scope)) return
      setSnapshot(result)
      setEnabledIds([...result.enabled_ids])
      loadedScope.current = scope
    } catch (problem) {
      if (ownTicket === ticket.current && catalogApi.current(scope) && problem?.code !== 'stale') setError(friendlyError(problem))
    } finally {
      if (ownTicket === ticket.current && catalogApi.current(scope)) { lock.current = false; setPending(false) }
    }
  }
  useEffect(() => {
    setSnapshot(null)
    setEnabledIds([])
    void load()
    return () => { ticket.current += 1; billingTicket.current += 1; loadedScope.current = null }
  }, [profile, connection, gateway, epoch])
  const save = async () => {
    const scope = loadedScope.current
    if (lock.current || !snapshot || !catalogApi.current(scope)) return
    const ownTicket = ++ticket.current
    lock.current = true
    setPending(true)
    setError('')
    setMessage('')
    try {
      const result = await catalogApi.save(scope, enabledIds, snapshot.models, snapshot.enabled_ids)
      if (ownTicket !== ticket.current || !catalogApi.current(scope)) return
      setSnapshot(result)
      setEnabledIds([...result.enabled_ids])
      setMessage('Список моделей для быстрого меню сохранён. Обновите панель FAL в чате, чтобы увидеть изменения.')
    } catch (problem) {
      if (ownTicket === ticket.current && catalogApi.current(scope) && problem?.code !== 'stale') setError(friendlyError(problem, true))
    } finally {
      if (ownTicket === ticket.current && catalogApi.current(scope)) { lock.current = false; setPending(false) }
    }
  }
  const ready = !!snapshot && catalogApi.current(loadedScope.current)
  const checkBilling = async () => {
    const scope = loadedScope.current
    if (!ready || billingLock.current || snapshot?.billing_key_configured !== true || !catalogApi.current(scope)) return
    const ownTicket = ++billingTicket.current
    billingLock.current = true
    setBillingPending(true)
    setBilling(null)
    try {
      const answer = await catalogApi.billing(scope)
      if (ownTicket === billingTicket.current && catalogApi.current(scope)) setBilling({ scope, result: answer })
    } catch {
      if (ownTicket === billingTicket.current && catalogApi.current(scope)) setBilling({ scope, result: { status: 'unavailable' } })
    } finally {
      if (ownTicket === billingTicket.current && catalogApi.current(scope)) {
        billingLock.current = false
        setBillingPending(false)
      }
    }
  }
  const billingDisplay = billing && catalogApi.current(billing.scope) ? billingView(billing.result) : null
  const enabled = new Set(enabledIds)
  const dirty = ready && [...new Set(snapshot.enabled_ids)].sort().join('\n') !== [...enabled].sort().join('\n')
  return h('section', { 'aria-label': 'Настройки FAL', style: { maxWidth: 960, margin: '0 auto', padding: 20, display: 'flex', flexDirection: 'column', gap: 16 } },
    h('h2', { style: { margin: 0 } }, 'FAL — изображения'),
    h('p', { style: { margin: 0, color: 'var(--ui-text-secondary)' } },
      'В новых чатах FAL выключен. Серая кнопка FAL означает автоматический выбор генератора, синяя — выбранную модель FAL. Избранное не включает FAL в чатах. Отметьте хотя бы одну модель семейства для быстрого меню чата; внутри семейства будут показаны все проверенные версии. Непроверенные варианты недоступны для запуска.'),
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: 8, padding: 14, border: '1px solid var(--ui-stroke-secondary)', borderRadius: 8 } },
      h('strong', {}, 'Ключ для проверки цен'),
      h('span', { role: 'status', style: { color: 'var(--ui-text-secondary)', fontSize: 12 } }, !snapshot ? 'Проверяем настройку…'
        : snapshot.billing_key_configured === true ? 'Ключ биллинга добавлен.' : 'Ключ биллинга не добавлен. Укажите его в защищённых настройках для проверки цен.'),
      snapshot?.billing_key_configured === true ? h(Button, { type: 'button', size: 'sm', variant: 'outline',
        disabled: billingPending || !ready, onClick: checkBilling, style: { alignSelf: 'flex-start' } },
        billingPending ? 'Проверяем списания…' : billing ? 'Обновить списания' : 'Проверить биллинг') : null,
      billingDisplay ? h('div', { role: 'status', style: { display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 } },
        h('span', {}, billingDisplay.label),
        billingDisplay.amount ? h('strong', {}, billingDisplay.amount) : null,
        billingDisplay.detail ? h('span', { style: { color: 'var(--ui-text-secondary)' } }, billingDisplay.detail) : null) : null,
      h(Button, { type: 'button', size: 'sm', variant: 'outline', onClick: () => host.navigate(nativeSettingsHref(catalogApi.capture().profile)),
        style: { alignSelf: 'flex-start' } }, 'Настроить ключи FAL')),
    h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 8 } },
      h(Button, { type: 'button', size: 'sm', onClick: save, disabled: pending || !ready || !dirty }, 'Сохранить быстрый список'),
      h(Button, { type: 'button', size: 'sm', variant: 'outline', disabled: pending, onClick: () => { if (!lock.current) void load(true) } }, 'Обновить каталог'),
      h(Button, { type: 'button', size: 'sm', variant: 'outline', onClick: () => host.navigate(nativeSettingsHref(catalogApi.capture().profile)) }, 'Ключ и общие параметры')),
    pending ? h('p', { role: 'status', style: { margin: 0 } }, 'Загружаем настройки…') : null,
    error ? h('p', { role: 'alert', style: { margin: 0 } }, error) : null,
    message ? h('p', { role: 'status', style: { margin: 0 } }, message) : null,
    snapshot?.stale || snapshot?.error ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Каталог устарел или временно недоступен. Обновите его перед выбором моделей; запуск изображения здесь не выполняется.') : null,
    snapshot?.updated_at ? h('span', { style: { color: 'var(--ui-text-tertiary)', fontSize: 12 } }, `Каталог обновлён: ${new Date(snapshot.updated_at * 1000).toLocaleString('ru-RU')}`) : null,
    h('div', { style: { display: 'flex', flexDirection: 'column', gap: 10 } },
      ...(snapshot?.models || []).map(model => h('label', { key: model.id, style: { display: 'flex', alignItems: 'flex-start', gap: 12, padding: 14, border: '1px solid var(--ui-stroke-secondary)', borderRadius: 8 } },
        h('input', { type: 'checkbox', checked: enabled.has(model.id), disabled: pending || !ready || (model.supported !== true && !enabled.has(model.id)),
          'aria-label': `Показывать ${model.display || model.id} в быстром меню`,
          onChange: event => {
            const checked = event.target.checked
            if (pending || lock.current || !catalogApi.current(loadedScope.current) ||
                (model.supported !== true && (checked || !enabled.has(model.id)))) return
            setEnabledIds(previous => checked ? [...new Set([...previous, model.id])] : previous.filter(id => id !== model.id))
            setMessage('')
          }, style: { marginTop: 4, flexShrink: 0 } }),
        h('div', { style: { display: 'flex', flexDirection: 'column', gap: 4, minWidth: 0, overflowWrap: 'anywhere' } },
          h('strong', {}, model.display || model.id),
          h('span', { style: { fontSize: 12, color: 'var(--ui-text-secondary)' } }, model.family || 'Изображения'),
          h('strong', {}, `${estimateLabel(model.price_preview)}${model.price_preview ? ' за 1 картинку (минимальные настройки)' : ''}`),
          model.price_preview?.settings_label ? h('span', { style: { fontSize: 12, color: 'var(--ui-text-secondary)' } }, russianLabel(model.price_preview.settings_label)) : null,
          model.prices ? h('details', {}, h('summary', { style: { cursor: 'pointer', fontSize: 12 } }, 'Расчёт тарифа'),
            h('span', { style: { fontSize: 12, color: 'var(--ui-text-secondary)' } }, priceLabel(model.prices))) : null,
          h('span', { style: { fontSize: 12, color: 'var(--ui-text-secondary)' } }, 'Оценка: зависит от качества, размера и числа картинок. Перед запуском потребуется подтверждение расходов.'),
          model.supported !== true ? h('span', { style: { fontSize: 12, color: 'var(--ui-text-secondary)' } }, model.reason ? russianLabel(model.reason) : 'Поддержка этой модели ещё не проверена.') : null,
          model.supported !== true && enabled.has(model.id) ? h('span', { style: { fontSize: 12, color: 'var(--ui-text-secondary)' } }, 'Выбрана ранее. Можно убрать из быстрого меню; запуск пока недоступен.') : null)))),
    snapshot && !snapshot.models.length ? h('p', {}, 'Каталог пока пуст. Обновите его или проверьте подключение в общих настройках.') : null)
}

export default {
  id: PLUGIN,
  name: 'FAL — изображения',
  defaultEnabled: false,
  register(ctx) {
    ctx.register({ id: 'composer-controls', area: COMPOSER_AREAS.actions, order: 70, render: () => h(FalPanel) })
    const page = { id: 'settings', title: 'FAL — изображения', icon: 'file-media', render: () => h(FalSettingsPage) }
    if (typeof ctx.registerSettingsPage === 'function') ctx.registerSettingsPage(page)
    else ctx.register({ ...page, area: SETTINGS_PLUGINS_AREA, data: { icon: page.icon } })
  }
}
