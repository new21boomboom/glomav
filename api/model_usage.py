"""Account for reported model usage without estimating failed requests."""
import json


def counters():
    return {'requests': 0, 'responses_with_usage': 0, 'input_tokens': None,
            'output_tokens': None, 'cached_input_tokens': None}


def record(stats, payload):
    usage = payload.get('usage') if isinstance(payload, dict) else None
    if not isinstance(usage, dict):
        return
    details = usage.get('prompt_tokens_details') or usage.get('input_tokens_details')
    cached = details.get('cached_tokens') if isinstance(details, dict) else None
    if cached is None:
        cached = usage.get('prompt_cache_hit_tokens')
    values = {'input_tokens': usage.get('prompt_tokens', usage.get('input_tokens')),
              'output_tokens': usage.get('completion_tokens', usage.get('output_tokens')),
              'cached_input_tokens': cached}
    valid = {key: value for key, value in values.items() if type(value) is int and value >= 0}
    if valid:
        stats['responses_with_usage'] += 1
        for key, value in valid.items():
            stats[key] = (stats[key] or 0) + value


def view(row):
    if not row:
        return None
    result = dict(row)
    result['model_usage'] = json.loads(result['model_usage']) if result.get('model_usage') else None
    return result
