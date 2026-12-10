"""Verified model/input subset exposed by the FAL plugin; no cached prices."""
import math

MODEL_CATALOG = [
    {'id': 'fal-ai/flux-2/klein/9b', 'display': 'FLUX.2 klein 9B',
     'quality_steps': {'fast': 4, 'balanced': 6, 'high': 8}},
    {'id': 'fal-ai/flux-2/klein/9b/base', 'display': 'FLUX.2 klein 9B Base',
     'quality_steps': {'fast': 12, 'balanced': 28, 'high': 40}},
    {'id': 'fal-ai/flux-2', 'display': 'FLUX.2',
     'quality_steps': {'fast': 12, 'balanced': 28, 'high': 40}},
]
MODEL_BY_ID = {row['id']: row for row in MODEL_CATALOG}
RESOLUTIONS = (512, 768, 1024, 1152, 1536, 2048)
DEFAULT_SETTINGS = {
    'model': 'fal-ai/flux-2/klein/9b', 'quality': 'fast', 'resolution': 1024,
    'aspect_ratio': 'square', 'num_images': 1, 'output_format': 'png',
    'max_estimate_usd': 0.02,
}


def normalize_settings(partial=None):
    """Merge a partial mapping into defaults, reject unsupported/ambiguous values."""
    if partial is None:
        partial = {}
    if not isinstance(partial, dict) or set(partial) - set(DEFAULT_SETTINGS):
        raise ValueError('invalid_settings')
    settings = {**DEFAULT_SETTINGS, **partial}
    if not isinstance(settings['model'], str) or settings['model'] not in MODEL_BY_ID:
        raise ValueError('unsupported_model')
    if settings['quality'] not in ('fast', 'balanced', 'high'):
        raise ValueError('unsupported_quality')
    if type(settings['resolution']) is not int or settings['resolution'] not in RESOLUTIONS:
        raise ValueError('unsupported_resolution')
    if settings['aspect_ratio'] not in ('square', 'landscape', 'portrait'):
        raise ValueError('unsupported_aspect_ratio')
    if (settings['model'] == 'fal-ai/flux-2' and settings['resolution'] == 512
            and settings['aspect_ratio'] != 'square'):
        raise ValueError('flux2_requires_both_sides_at_least_512')
    if type(settings['num_images']) is not int or not 1 <= settings['num_images'] <= 4:
        raise ValueError('invalid_image_count')
    if settings['output_format'] not in ('png', 'jpeg', 'webp'):
        raise ValueError('unsupported_output_format')
    limit = settings['max_estimate_usd']
    if type(limit) not in (int, float) or not math.isfinite(limit) or not 0.001 <= limit <= 10:
        raise ValueError('invalid_cost_limit')
    return settings


def dimensions(settings):
    long_side = settings['resolution']
    short_side = max(16, round(long_side * 2 / 3 / 16) * 16)
    if settings['aspect_ratio'] == 'square':
        return long_side, long_side
    if settings['aspect_ratio'] == 'landscape':
        return long_side, short_side
    return short_side, long_side
