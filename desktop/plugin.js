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
    async cap(scope,profile_cap,previous_cap) {
      check(scope)
      const result=await requestScoped(bridge,scope,`plugin.${PLUGIN}.catalog.set`,{profile_cap,previous_cap},current)
      check(scope)
      if(!result?.usage)throw fault('invalid_snapshot')
      return result.usage
    },
    async balance(scope) {
      check(scope)
      const result=await requestScoped(bridge,scope,`plugin.${PLUGIN}.billing.get`,{balance_only:true},current)
      check(scope)
      return result
    },
    async billing(scope) {
      check(scope)
      const result = await requestScoped(bridge, scope, `plugin.${PLUGIN}.billing.get`, {}, current)
      check(scope)
      if (!result || typeof result.status !== 'string') throw fault('invalid_snapshot')
      return result
    },
    async rates(scope) {
      check(scope)
      const data=await requestScoped(bridge,scope,`plugin.${PLUGIN}.catalog.get`,{rates_only:true},current)
      check(scope)
      return data
    },
    async load(scope, refresh = false, stacksOnly=false) {
      check(scope)
      await checkPluginRpc(bridge, scope, current)
      return unpack(await requestScoped(bridge, scope, `plugin.${PLUGIN}.catalog.get`, stacksOnly?{stacks_only:true}:{ refresh: !!refresh }, current), scope)
    },
    async stacks(scope, stacks, previous, limits, prior_limits, names, prior_menu) {
      check(scope)
      return unpack(await requestScoped(bridge,scope,`plugin.${PLUGIN}.catalog.set`,prior_menu?{menu:{groups:stacks,limits,names},prior_menu,stacks_only:true}:{stacks,previous,limits,prior_limits,stacks_only:true},current),scope)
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
    .map(price => `${Number(price.unit_price)} ${price.currency} / ${RU_LABELS[price.unit.toLowerCase()]||price.unit}`)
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
  if (String(error?.message||error).includes('custom_set_in_use')) return 'Этот набор используется в чате. Сначала переключите его на другой режим.'
  if (String(error?.message||error).includes('sets_changed_reload')) return 'Наборы уже изменены. Обновите страницу.'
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
          boxShadow: active ? '0 0 0 2px rgba(37,99,235,0.18)' : 'none' } }, active && title?.includes('Нет ключа')?'FAL !':'FAL')),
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
  return h('button', { type:'button', onClick:fn, disabled, style:{ border:0,fontWeight:600,opacity:disabled ? .55 : 1,
    borderRadius:12, padding:'9px 15px', background:label==='Сохранить наборы'?'#0071e3':'var(--ui-bg-secondary,#eeeef2)', color:label==='Сохранить наборы'?'white':'inherit', cursor:disabled?'default':'pointer' } }, label)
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
          ['fal-ai/clarity-upscaler','Clarity · увеличение с уточнением деталей'],
          ['fal-ai/flux-lora/inpainting','FLUX · правка по маске'],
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
function Studio({scope,disabled}) {
  const [page,setPage]=useState(null)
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
      else {
        setPage(result)
        setCap(String(result.cap??''))
        setRemember(result.remember)
      }
    } catch { if (n===current.current) setError('Нет ответа от FAL. Проверьте подключение и ключ этого профиля.') }
    finally { if (n===current.current) setPending(false) }
  }
  const locked=pending||disabled
  return h('div',{style:studioStack},
    h('div',{style:studioRow},studioButton(page?'Скрыть галерею':'Галерея и бюджет',()=>page?setPage(null):query('list'),locked),
      page && studioButton('Собрать PDF · '+jobs.length,()=>query('pdf',{jobs}),locked||!jobs.length)),
    documentPath && h('div',{style:studioStack},'PDF готов',h('input',{readOnly:true,value:documentPath,onFocus:e=>e.target.select()})),
    pending && h('span',{role:'status'},'Проверяем данные…'),
    error && h('span',{role:'alert'},error),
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
        item.prompt && h('textarea',{readOnly:true,value:item.prompt,onFocus:e=>e.target.select()}))),
      h('div',{style:studioRow},studioButton('Назад',()=>query('list',{offset:page.offset-12}),locked||!page.offset),
        studioButton('Далее',()=>query('list',{offset:page.offset+12}),locked||page.offset+12>=page.total))),
    h('small',null,'Для видео напишите в чате «Создай видео…». Wan 2.2 · 580p · 16:9 · один ролик с отдельным подтверждением.'))
}

function photoChoices(catalog, tier, use) {
  return catalog.filter(m=>m.photo_set===tier && (use==='draw' || (m.editing && (use==='edit' || m.supports_mask))))
}

let requestedTier='auto'
function RateCard({tariffs,id,special}){
  if(!tariffs||tariffs.missing_key)return h('small',null,tariffs?'Добавьте ключ FAL':'Загрузка цен…')
  const rows=tariffs.examples?.[id], one=rows?.['1']
  const money=(r,op)=>Number.isFinite(r[op])?'≈ $'+r[op].toLocaleString('ru-RU',{maximumFractionDigits:9}):(r[op+'_reason']||'нет оценки')
  const line=r=>money(r,'create')+('edit' in r?' · правка '+money(r,'edit'):'')
  const sizes=Object.keys(rows||{}).map(Number).sort((a,b)=>a-b)
  const unit=priceLabel(tariffs.rates?.[id])
  return h('div',{style:{fontSize:12,lineHeight:1.55,color:'var(--ui-text-secondary)'}},
    special&&h('span',null,'Тариф · '+priceLabel(tariffs.rates?.[id])),
    !special&&h('span',null,one && Number.isFinite(one.create)?'1K · '+line(one):'Тариф · '+unit),
    h('details',null,h('summary',{style:{cursor:'pointer',fontSize:11,color:'var(--ui-accent, #3478ce)'}},'Цены подробнее'),
      h('div',{style:{padding:10,borderRadius:10,background:'var(--ui-bg-secondary)',fontVariantNumeric:'tabular-nums'}},
        sizes.map(k=>h('div',{key:k,style:{padding:'3px 0'}},(Number.isInteger(k)?k+'K · ':'')+(k*1024)+' × '+(k*1024)+' — '+line(rows[k]))),
        sizes.length>0&&h('div',null,'Максимальный квадрат в плагине · '+(sizes.at(-1)*1024)+' × '+(sizes.at(-1)*1024)),
        !special&&!sizes.length&&h('div',null,'Нет данных для расчёта. Обновите каталог.'),
        rows&&h('div',null,'Квадрат, быстро, PNG. Размер номинальный. Правка — один пример FAL. '+(one?.rounded?'Мегапиксели округлены вверх.':'')),
        h('div',null,'Тариф за единицу · '+unit),
        tariffs.edits?.[id]&&h('div',null,'Правка · '+priceLabel(tariffs.rates?.[tariffs.edits[id]])))))
}
const tierNames={economy:'Эконом',standard:'Средний',pro:'Топ',custom:'Пользовательский'}
function matchesTool(row,filter,checked) {
  if(filter==='chosen')return checked
  if(filter==='create')return !row.special||['flux_pro','flux_max','ideogram','recraft'].includes(row.operation)
  if(filter==='edit')return row.edit||['flux_pro_edit','flux_max_edit','ideogram','inpaint'].includes(row.operation)
  if(filter==='mask')return row.mask||row.operation==='inpaint'
  if(filter==='upscale')return ['upscale','clarity'].includes(row.operation)
  if(filter==='layers')return row.operation==='layers'
  return true
}

function StackEditor({snapshot,disabled,onSave,tariffs=null}) {
  const [filter,setFilter]=useState('all')
  const initial=snapshot.menu?.groups||{custom:[],...snapshot.stacks}
  const [tier,setTier]=useState(initial[requestedTier]?requestedTier:(snapshot.menu?'auto':'economy'))
  const [names,setNames]=useState(snapshot.menu?.names||tierNames)
  const auto=tier==='auto'
  const labels=Object.values(names).map(x=>x.trim().toLowerCase())
  const validNames=labels.every(Boolean)&&new Set(labels).size===labels.length
  const [query,setQuery]=useState('')
  const [groups,setGroups]=useState(initial)
  const defaults=snapshot.menu?.limits||{custom:.03,...(snapshot.limits||{economy:.03,standard:.10,pro:.50})}
  const [limits,setLimits]=useState(defaults)
  const prices=Object.fromEntries(Object.entries(limits).map(([k,v])=>[k,Number(String(v).trim().replace(',','.'))]))
  const validPrices=Object.values(limits).every(v=>/^(?:\d+(?:[.,]\d+)?|[.,]\d+)$/.test(String(v).trim()))&&Object.values(prices).every(v=>Number.isFinite(v)&&v>=.001&&v<=10)
  const choices=snapshot.choices
  const byId=new Map(choices.map(c=>[c.id,c]))
  const ids=groups[tier]
  const visible=[...ids,...choices.map(c=>c.id).filter(id=>!ids.includes(id))].filter(id=>{
    const row=byId.get(id)||{}
    return matchesTool(row,filter,ids.includes(id))&&(id+' '+(row.label||'')).toLowerCase().includes(query.trim().toLowerCase())
  })
  const valid=Object.entries(groups).every(([key,list])=>(key.startsWith("custom")&&!list.length)||list.some(id=>byId.has(id)&&!byId.get(id).special))
  const update=list=>setGroups({...groups,[tier]:list})
  return h('section',{style:{...studioStack,border:'1px solid var(--ui-stroke-secondary)',borderRadius:12,padding:14}},

    h('small',null,'Для моделей показана оценка за 1K, для инструментов — тариф за единицу. Итог зависит от запроса.'),
    h('div',{role:'group','aria-label':'Режим FAL',style:{...studioRow,gap:3,background:'var(--ui-bg-secondary,#eeeef2)',borderRadius:14,padding:4}},
      ...Object.entries(names).map(([id,label])=>
        h('button',{key:id,type:'button',disabled,'aria-pressed':tier===id,
          style:{flex:'1 1 clamp(92px, (600px - 100%) * 100, 30%)',minWidth:0,minHeight:36,border:0,borderRadius:10,overflowWrap:'anywhere',fontWeight:600,
            color:tier===id?'#fff':'inherit',background:tier===id?'#0071e3':'transparent',cursor:'pointer',
            boxShadow:tier===id?'0 2px 6px #0002':'none'},
          onClick:()=>{requestedTier=id;setQuery('');setFilter('all');setTier(id)}},(label||'Набор')+' · '+groups[id].length))),
    snapshot.menu&&!auto&&h('label',{style:studioStack},'Название набора',
      h('input',{type:'text',maxLength:32,disabled,value:names[tier],onChange:e=>setNames({...names,[tier]:e.target.value}),
        style:{width:'100%',boxSizing:'border-box',padding:8,borderRadius:8,border:'1px solid var(--ui-stroke-secondary)'}})),
    !validNames&&h('span',{role:'alert'},'Введите разные непустые названия.'),
    h('label',{style:studioStack},'Порог за запрос, USD · '+names[tier],
      h('input',{key:tier,type:'text',inputMode:'decimal',disabled,value:limits[tier],
        style:{width:'100%',boxSizing:'border-box',padding:8,borderRadius:6,border:'1px solid var(--ui-stroke-secondary)'},
        onChange:e=>setLimits({...limits,[tier]:e.target.value})})),
    !validPrices&&h('span',{role:'alert'},'Введите сумму от 0,001 до 10 USD для каждого набора.'),
    h('input',{type:'search',placeholder:'Поиск модели',value:query,'aria-label':'Поиск модели',onChange:e=>setQuery(e.target.value),
        style:{padding:'8px 12px',borderRadius:12,border:'1px solid var(--ui-stroke-secondary)',background:'var(--ui-bg-secondary)',color:'inherit',width:'100%',boxSizing:'border-box'}}),
    h('div',{style:studioRow},
      h('select',{'aria-label':'Фильтр по возможностям',disabled,value:filter,onChange:e=>setFilter(e.target.value),
        style:{flex:'1 1 160px',padding:7,borderRadius:9,background:'var(--ui-bg-secondary)',color:'inherit'}},
        ...Object.entries({all:'Все возможности',chosen:'Только выбранные',create:'Создание',edit:'Правка фото',mask:'По маске',upscale:'Увеличение',layers:'Слои'})
          .map(([value,label])=>h('option',{key:value,value},label))),
      h('small',null,'Найдено · '+visible.length)),
    h('small',null,auto?'ИИ выбирает из всего каталога с учётом задачи и цены. Для ручного выбора откройте набор.':'Первая совместимая модель имеет приоритет. Добавьте хотя бы одну модель генерации. Пустой пользовательский набор отключён.'),
    !visible.length&&h('small',{role:'status'},'Совпадений нет. Измените поиск или фильтр.'),
    h('div',{style:{maxHeight:'min(49vh,540px)',overflow:'auto',border:'1px solid var(--ui-stroke-secondary,#8883)',borderRadius:16}},
      h('table',{'aria-label':'Модели и цены FAL',style:{borderCollapse:'separate',borderSpacing:0,width:'100%',tableLayout:'fixed',textAlign:'left',fontSize:13}},
        h('thead',null,h('tr',null,...['Модель','Возможности','Цена, USD'].map((title,i)=>
          h('th',{key:title,scope:'col',style:{position:'sticky',top:0,zIndex:1,background:'var(--ui-bg-secondary,#eeeef2)',padding:'10px 8px',fontSize:12,overflowWrap:'anywhere',width:['35%','27%','38%'][i]}},title)))),
        h('tbody',null,...visible.map(id=>{
          const checked=ids.includes(id),row=byId.get(id)||{}
          const cell={padding:'12px 8px',borderTop:'1px solid var(--ui-stroke-secondary,#8882)',overflowWrap:'anywhere',verticalAlign:'middle'}
          const features=Object.entries({create:'Создание',edit:'Правка',mask:'Маска',layers:'Слои',upscale:'Увеличение'}).filter(([k])=>matchesTool(row,k,checked))
          return h('tr',{key:id,style:{background:!auto&&checked?'rgba(0,122,255,.07)':'transparent'}},
            h('td',{style:cell},h('label',{style:{display:'flex',gap:8,alignItems:'center',fontWeight:600,cursor:auto?'default':'pointer'}},
              !auto&&h('input',{type:'checkbox',disabled,checked,style:{width:17,height:17,flexShrink:0,accentColor:'#007aff'},
                onChange:()=>update(checked?ids.filter(x=>x!==id):[...ids,id])}),row.label||id),
              !auto&&checked&&!row.special&&id!==ids[0]&&h('button',{type:'button',disabled,onClick:()=>update([id,...ids.filter(x=>x!==id)]),
                style:{background:'transparent',color:'var(--ui-accent,#0071e3)',cursor:'pointer',border:0,fontSize:12,padding:5}},'↑ Приоритет')),
            h('td',{style:cell},h('div',{style:{...studioRow,gap:4}},...features.map(([k,label])=>h('span',{key:k,style:{background:'var(--ui-bg-secondary,#eeeef2)',padding:'3px 7px',borderRadius:9,fontSize:11,maxWidth:'100%'}},label)))),
            h('td',{style:{...cell,fontVariantNumeric:'tabular-nums'}},h(RateCard,{tariffs,id,special:row.special})))
        })))),
    !valid&&h('span',{role:'alert'},'Добавьте модель генерации в каждый непустой набор.'),
    studioButton('Сохранить наборы',()=>onSave(groups,prices,names),disabled||!valid||!validPrices||!validNames||(JSON.stringify(names)===JSON.stringify(snapshot.menu?.names||tierNames)&&JSON.stringify(groups)===JSON.stringify(initial)&&JSON.stringify(prices)===JSON.stringify(defaults))))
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
  const act = async (method, scopeName) => {
    const scope = loadedScope.current
    if (!scope || !api.current(scope) || lock.current || disabled) return
    const ticket = ++sequence.current
    lock.current = true
    setPending(true)
    setError('')
    setMessage('')
    try {
      const params = method === 'stack' ? {scope:'chat',stack:scopeName} : method === 'source' ? { scope: 'chat', image_source: scopeName } : {}
      const result = await api.mutate(scope, ['stack','source'].includes(method) ? 'set' : method, params)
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
  const names=snapshot?.set_names||tierNames
  const title = !sessionId ? 'FAL · откройте чат' : loading ? 'FAL · загрузка параметров…'
    : active ? 'FAL · '+(names[snapshot.stack]||'Прежние настройки')+(snapshot.key_configured?'':' · Нет ключа') : 'FAL выключен · Только генератор чата'
  const controls = []
  if (draft && snapshot) {
    controls.push(h('div',{key:'tiers',style:{display:'grid',gridTemplateColumns:'repeat(2,minmax(0,1fr))',gap:6}},
      ...Object.entries(names).map(([id,label])=>{
        const chosen=active && snapshot.stack===id
        return h('button',{key:id,type:'button','aria-pressed':chosen,disabled:disabled||chosen,
          onClick:()=>{if(snapshot.ready_sets?!snapshot.ready_sets.includes(id):id==='custom'&&!snapshot.custom_ready){requestedTier=id;setExpanded(false);host.navigate(pluginSettingsHref(PLUGIN))}else return act('stack',id)},style:{overflowWrap:'anywhere',background:chosen?'#0071e3':'var(--ui-bg-secondary, #edf1f8)',
            color:chosen?'white':'var(--ui-text-primary)',border:'1px solid var(--ui-stroke-secondary)',
            borderRadius:13,padding:'12px 6px',fontWeight:600,cursor:chosen?'default':'pointer'}},label)
      })))
    controls.push(h('small',{key:'note'},active
      ? (snapshot.stack?'Hermes подберёт модель по задаче.'+(snapshot.effective_limit?' Порог $'+snapshot.effective_limit+' за запрос.':''):'Сохранены прежние параметры. Выберите набор для автоподбора.')
      : 'Сейчас используется только генератор чата. Выберите набор, чтобы включить FAL.'))
    if (active) {
      if(scopeReady && expanded) controls.push(h(Studio,{key:JSON.stringify([sessionId,profile,connection,activationEpoch]),scope:loadedScope.current,disabled}))
      controls.push(h(Button,{key:'off',type:'button',size:'sm',variant:'text',disabled,onClick:()=>act('source','chat')},'Отключить FAL в этом чате'))
    controls.push(h('div', { key: 'consent', style: { display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 8, color: 'var(--ui-text-secondary)', fontSize: 12 } },
      h('span', {}, snapshot.consent === 'granted' ? 'Разрешение для этого чата получено.' : 'При первой генерации подтвердите расходы для этого чата.'),
      snapshot.consent === 'granted' ? h(Button, { type: 'button', size: 'sm', variant: 'text', disabled, onClick: () => act('revoke') }, 'Отозвать разрешение') : null
    ))
    }
  }
  return h(FalPopover, { active, open: expanded && !!sessionId, onOpenChange: setExpanded, disabled: !sessionId, title },
    expanded && sessionId ? h(React.Fragment, {},
      busy ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'Чат отвечает. Параметры можно изменить после завершения.') : null,
      loading ? h('p', { role: 'status', style: { margin: 0 } }, 'Загружаем параметры…') : null,
      snapshot && snapshot.image_source === 'fal' && !snapshot.key_configured ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, 'FAL включён, но в этом профиле нет ключа. Откройте «Ключ и настройки». Другие генераторы не используются.') : null,
      ...controls,
      snapshot?.recovery_warning ? h('p', { role: 'alert', style: { margin: 0, color: 'var(--ui-text-primary)' } }, snapshot.recovery_warning) : null,
      error ? h('p', { role: 'alert', style: { margin: 0, color: 'var(--ui-text-primary)' } }, error) : null,
      message ? h('p', { role: 'status', style: { margin: 0, color: 'var(--ui-text-secondary)' } }, message) : null,
      h('div', { style: { display: 'flex', flexWrap: 'wrap', gap: 10, alignItems: 'center' } },
        h(Button, { type: 'button', size: 'sm', variant: 'text', onClick: openSettings }, 'Ключ и настройки'),
        h(Button, { type: 'button', size: 'sm', variant: 'text', disabled: loading || pending, onClick: () => setRefresh(value => value + 1) }, 'Обновить'),
        h(Button, {type:'button',size:'sm',variant:'text',onClick:()=>{requestedTier=snapshot?.stack||'auto';setExpanded(false);host.navigate(pluginSettingsHref(PLUGIN))}},'Настроить наборы')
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
  const [balance,setBalance]=useState('')
  const [balanceBusy,setBalanceBusy]=useState(false)
  const [cap,setCap]=useState('')
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [message, setMessage] = useState('')
  const [tariffs,setTariffs]=useState(null)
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
    setBalance('')
    setBalanceBusy(false)
    billingTicket.current += 1
    billingLock.current = false
    setBilling(null)
    setBillingPending(false)
    setPending(true)
    setError('')
    setMessage('')
    try {
      const result = await catalogApi.load(scope, refresh, true)
      if (ownTicket !== ticket.current || !catalogApi.current(scope)) return
      setSnapshot(result)
      if(!refresh||!snapshot)setCap(String(result.usage?.cap??''))
      setTariffs(null)
      const showRates=data=>{
        if(loadedScope.current===scope && catalogApi.current(scope)) setTariffs(data||{})
      }
      void catalogApi.rates(scope).then(showRates,()=>showRates({}))
      loadedScope.current = scope
    } catch (problem) {
      if (ownTicket === ticket.current && catalogApi.current(scope) && problem?.code !== 'stale') setError(friendlyError(problem))
    } finally {
      if (ownTicket === ticket.current && catalogApi.current(scope)) { lock.current = false; setPending(false) }
    }
  }
  useEffect(() => {
    setSnapshot(null)
    loadedScope.current=null
    void load()
    return () => { ticket.current += 1; billingTicket.current += 1; loadedScope.current = null }
  }, [profile, connection, gateway, epoch])
  const save = async (groups,limits,names) => {
    const scope = loadedScope.current
    if (lock.current || !snapshot || !catalogApi.current(scope)) return
    const ownTicket = ++ticket.current
    lock.current = true
    setPending(true)
    setError('')
    setMessage('')
    try {
      const result = await catalogApi.stacks(scope,groups,snapshot.stacks,limits,snapshot.limits,names,snapshot.menu)
      if (ownTicket !== ticket.current || !catalogApi.current(scope)) return
      setSnapshot(result)
      setMessage('Наборы сохранены.')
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
  const checkBalance=async()=>{
    const scope=loadedScope.current
    if(!ready||balanceBusy||lock.current||!snapshot.billing_key_configured)return
    const seq=ticket.current
    setBalanceBusy(true)
    try{
      const data=await catalogApi.balance(scope)
      if(seq===ticket.current&&catalogApi.current(scope))setBalance(data?.status==='ok'&&typeof data.balance_usd==='string'&&Number.isFinite(Number(data.balance_usd))&&data.balance_usd.trim()
        ?'Баланс FAL · $'+data.balance_usd.replace('.',','):'Баланс недоступен. Проверьте права ключа биллинга.')
    }catch{if(seq===ticket.current&&catalogApi.current(scope))setBalance('Баланс недоступен.')}
    finally{if(seq===ticket.current&&catalogApi.current(scope))setBalanceBusy(false)}
  }
  const usage=ready?snapshot.usage:null
  const raw=cap.trim().replace(',','.')
  const amount=raw===''?null:Number(raw)
  const valid=amount===null||(/^(?:[0-9]+(?:[.][0-9]+)?|[.][0-9]+)$/.test(raw)&&amount<=10000)
  const saveCap=async()=>{
    if(!ready||lock.current||!usage||!valid||balanceBusy)return
    const scope=loadedScope.current,seq=++ticket.current
    lock.current=true
    setPending(true);setError('');setMessage('')
    try{
      const result=await catalogApi.cap(scope,amount,usage.cap)
      if(seq!==ticket.current||!catalogApi.current(scope))return
      setSnapshot({...snapshot,usage:result});setCap(String(result.cap??''));setMessage('Бюджет сохранён.')
    }catch{if(seq===ticket.current&&catalogApi.current(scope))setError('Не удалось сохранить бюджет. Обновите данные.')}
    finally{if(seq===ticket.current&&catalogApi.current(scope)){lock.current=false;setPending(false)}}
  }
  const panel={...studioStack,border:'1px solid var(--ui-stroke-secondary)',borderRadius:14,padding:14}
  const money=n=>Number.isFinite(n)?'$'+n.toLocaleString('ru-RU',{maximumFractionDigits:8}):'—'
  return h('section',{'aria-label':'Настройки FAL',style:{...studioStack,maxWidth:920,margin:'0 auto',padding:16,fontFamily:'-apple-system, BlinkMacSystemFont, Segoe UI, sans-serif',gap:15}},
    h('section',{style:panel},
      h('strong',null,'Подключение'),
      h('div',{style:studioRow},
        h('span',null,!ready?'Проверяем настройку…':snapshot.key_configured?'Ключ FAL добавлен.':'Добавьте ключ FAL.'),
        h('span',null,!ready?'':snapshot.billing_key_configured?'Ключ биллинга добавлен.':'Ключ биллинга не добавлен.')),
      h('div',{style:studioRow},
        studioButton('Ключи и параметры',()=>host.navigate(nativeSettingsHref(catalogApi.capture().profile))),
        snapshot?.billing_key_configured&&studioButton(balanceBusy?'Проверяем…':'Проверить баланс',checkBalance,!ready||pending||balanceBusy)),
      balance&&h('span',{role:'status'},balance),
      ready&&snapshot.key_configured&&h('small',{role:'status'},!tariffs?'Проверяем соединение…':
        Object.keys(tariffs.rates||{}).length?'Соединение с FAL проверено по тарифам.':'Тарифы не получены. Проверьте подключение и ключ FAL.')),
    h('div',{style:{...studioRow,justifyContent:'space-between',marginTop:8}},
      h('strong',null,'Наборы моделей'),
      h(Button,{type:'button',size:'sm',variant:'outline',style:{borderRadius:12,padding:'8px 14px',background:'var(--ui-bg-secondary,#eeeef2)',color:'inherit',border:0,fontWeight:600},disabled:pending||balanceBusy,onClick:()=>{if(!lock.current)void load(true)}},'Обновить каталог')),
    pending&&h('small',{role:'status'},'Обновляем данные…'),
    error&&h('span',{role:'alert'},error),
    message&&h('span',{role:'status'},message),

    ready&&snapshot.stacks&&h(StackEditor,{key:JSON.stringify([profile,connection,epoch,snapshot.menu,snapshot.stacks,snapshot.limits]),snapshot,tariffs,disabled:pending||balanceBusy,onSave:save}),
    h('section',{style:panel},
      h('strong',null,'Расходы профиля'),
      usage&&h('div',{style:studioStack},
        h('div',{style:studioRow},h('strong',null,'Сегодня · '+money(usage.today)),h('strong',null,'За месяц · '+money(usage.month))),
        h('small',null,'Плановые суммы с резервом по всем чатам профиля. Периоды по UTC.'),
        h('label',{style:studioRow},'Месячный лимит, USD',
          h('input',{type:'text',inputMode:'decimal',value:cap,disabled:pending,placeholder:'Без лимита',style:{maxWidth:125,padding:6,borderRadius:8},
            onChange:e=>setCap(e.target.value)})),
        h('small',null,'Пустое поле снимает лимит. Ноль блокирует новые платные запросы. Лимиты чатов сохраняются.'),
        !valid&&h('small',{role:'alert'},'Введите число от 0 до 10 000.'),
        studioButton('Сохранить бюджет',saveCap,pending||balanceBusy||!valid||amount===usage.cap),
        h('details',null,h('summary',{style:{cursor:'pointer'}},'Последние операции за месяц'),
          !usage.recent.length&&h('p',null,'Операций пока нет.'),
          ...usage.recent.map((row,i)=>h('div',{key:i,style:{...studioRow,paddingBlock:5,overflowWrap:'anywhere'}},
            new Date(row.at*1000).toLocaleString('ru-RU',{timeZone:'UTC'})+' · '+row.model+' · '+({COMPLETED:'Готово',FAILED:'Ошибка',SUBMITTING:'Отправка',PENDING:'В очереди'}[row.state]||row.state)+' · '+money(row.usd))))),
      h('small',null,'Подтверждённые списания FAL · до 50 запросов за последние 30 дней.'),
      snapshot?.billing_key_configured === true ? h(Button, { type: 'button', size: 'sm', variant: 'outline',
        disabled: billingPending || !ready, onClick: checkBilling, style: { alignSelf: 'flex-start' } },
        billingPending ? 'Проверяем списания…' : billing ? 'Обновить списания' : 'Проверить биллинг') : null,
      billingDisplay ? h('div', { role: 'status', style: { display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 } },
        h('span', {}, billingDisplay.label),
        billingDisplay.amount ? h('strong', {}, billingDisplay.amount) : null,
        billingDisplay.detail ? h('span', { style: { color: 'var(--ui-text-secondary)' } }, billingDisplay.detail) : null) : null,
      null))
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
