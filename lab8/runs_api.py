# -*- coding: utf-8 -*-
"""Сервис журнала прогонов: Flask-приложение, Blueprint и слой сервиса.

Запуск::

    python runs_api.py

Запросы идут через ``app.test_client()`` в ноутбуке; этот модуль позволяет
поднять настоящий сервер ``http://127.0.0.1:5000``.
"""
from __future__ import annotations

import math
import os
import re

import numpy as np
import pandas as pd
from flask import (Blueprint, Flask, Response, jsonify, make_response,
                   render_template, render_template_string, request, url_for)
from sklearn.linear_model import LinearRegression

# ---------------------------------------------------------------------------
# Данные и модель (тот же генератор, что и в ноутбуке: default_rng(42))
# ---------------------------------------------------------------------------
rng = np.random.default_rng(42)
N = 1200

RIG_SHIFT = {'A': 0.0, 'B': 6.5, 'C': 12.0}
MODE_LATENCY = {'baseline': 18.0, 'tuning': 27.0, 'stress': 55.0}

rig = rng.choice(list(RIG_SHIFT), N, p=[0.5, 0.3, 0.2])
mode = rng.choice(list(MODE_LATENCY), N, p=[0.45, 0.35, 0.20])
day = pd.date_range('2026-02-02', periods=N, freq='30min')
temperature_c = np.round(rng.normal(62, 5, N) + [RIG_SHIFT[r] for r in rig], 1)
latency_ms = np.round(rng.normal([MODE_LATENCY[m] for m in mode], 4.0), 2)
error_rate = np.round(np.clip(0.004 + (temperature_c - 62) * 0.0006
                              + rng.normal(0, 0.002, N), 0.0, 0.2), 4)
quality = np.round(np.clip(100 - (temperature_c - 60) * 0.45
                           - latency_ms * 0.12 + rng.normal(0, 2.5, N),
                           40, 100), 1)

df = pd.DataFrame({'run_id': [f'R{i:04d}' for i in range(N)], 'day': day,
                   'rig': rig, 'mode': mode, 'temperature_c': temperature_c,
                   'latency_ms': latency_ms, 'error_rate': error_rate,
                   'quality': quality})

STANDS = ['A', 'B', 'C']
MODES = ['baseline', 'tuning', 'stress']
FEATURES = ['temperature_c', 'latency_ms']
BOUNDS = {'temperature_c': (40.0, 100.0), 'latency_ms': (1.0, 200.0)}

MODEL = LinearRegression().fit(df[FEATURES].to_numpy(),
                               df['quality'].to_numpy())
COEFFICIENTS = {'temperature_c': round(float(MODEL.coef_[0]), 3),
                'latency_ms': round(float(MODEL.coef_[1]), 3),
                'intercept': round(float(MODEL.intercept_), 2)}

DRAFT: list[dict] = []  # черновики, созданные POST /api/runs


# ---------------------------------------------------------------------------
# Слой сервиса: ни одного упоминания Flask ниже до раздела маршрутов
# ---------------------------------------------------------------------------
def predict_row(temperature_c: float, latency_ms: float) -> float:
    """Качество по двум признакам: возвращает только обученная модель."""
    value = MODEL.predict([[float(temperature_c), float(latency_ms)]])[0]
    return round(float(value), 2)


def summarize(limit: int = 5) -> list[dict]:
    """Худшие прогоны журнала списком словарей, пригодных для jsonify."""
    worst = df.nsmallest(limit, 'quality')
    return [{'run_id': str(r.run_id), 'day': str(r.day)[:16],
             'rig': str(r.rig), 'mode': str(r.mode),
             'temperature_c': float(r.temperature_c),
             'latency_ms': float(r.latency_ms),
             'quality': float(r.quality)}
            for r in worst.itertuples()]


def worst_runs(limit: int = 5) -> list[dict]:
    """Слой сервиса: худшие прогоны журнала, JSON-безопасные."""
    return summarize(limit)


def run_payload(run_id: str) -> dict:
    """Строка журнала в виде JSON-безопасного словаря."""
    found = df.loc[df['run_id'] == run_id]
    if found.empty:
        return {}
    r = found.iloc[0]
    return {'run_id': str(r['run_id']), 'rig': str(r['rig']),
            'mode': str(r['mode']),
            'temperature_c': float(r['temperature_c']),
            'latency_ms': float(r['latency_ms']),
            'quality': float(r['quality']),
            'model_quality': predict_row(float(r['temperature_c']),
                                         float(r['latency_ms']))}


def row_to_dict(row) -> dict:
    """Одна строка журнала в JSON-безопасном виде."""
    return {'run_id': str(row.run_id), 'day': str(row.day)[:16],
            'rig': str(row.rig), 'mode': str(row.mode),
            'temperature_c': float(row.temperature_c),
            'latency_ms': float(row.latency_ms),
            'quality': float(row.quality)}


def filtered_runs(rig: str | None, mode: str | None,
                  limit: int) -> tuple[list[dict], int]:
    """Отбор и пагинация в слое сервиса; возвращает items и total."""
    part = df
    if rig:
        part = part.loc[part['rig'] == rig]
    if mode:
        part = part.loc[part['mode'] == mode]
    total = int(len(part))
    worst = part.nsmallest(limit, 'quality')
    return [row_to_dict(row) for row in worst.itertuples()], total


def validate(payload: object) -> list[str]:
    """Все границы контракта тела предсказания."""
    if not isinstance(payload, dict):
        return ['тело должно быть JSON-объектом']
    problems: list[str] = []
    extra = sorted(set(payload) - set(BOUNDS))
    if extra:
        problems.append(f'неизвестные поля: {", ".join(extra)}')
    for field, (low, high) in BOUNDS.items():
        if field not in payload:
            problems.append(f'нет поля {field}')
            continue
        value = payload[field]
        if value is None:
            problems.append(f'{field}: нужно число, получено None')
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            problems.append(f'{field}: нужно число')
            continue
        if isinstance(value, float) and not math.isfinite(value):
            problems.append(f'{field}: NaN/inf недопустимы')
            continue
        if not low <= float(value) <= high:
            problems.append(f'{field}: вне [{low}, {high}]')
    return sorted(problems)


def aggregate_rigs() -> dict:
    """Сводка по стендам: ни одного упоминания Flask в этом коде."""
    grouped = df.groupby('rig', observed=True).agg(
        n=('run_id', 'size'),
        temp=('temperature_c', 'mean'),
        latency=('latency_ms', 'median'),
        quality=('quality', 'mean'))
    return {str(key): {'n': int(value['n']),
                       'temp': round(float(value['temp']), 2),
                       'latency': round(float(value['latency']), 2),
                       'quality': round(float(value['quality']), 2)}
            for key, value in grouped.to_dict('index').items()}


# ---------------------------------------------------------------------------
# Blueprint: все маршруты /api
# ---------------------------------------------------------------------------
api = Blueprint('api', __name__, url_prefix='/api')


@api.get('/runs')
def list_runs() -> tuple[Response, int]:
    """GET /api/runs: фильтры rig/mode, limit и заголовок X-Total-Count."""
    rig_arg = request.args.get('rig')
    mode_arg = request.args.get('mode')
    limit = request.args.get('limit', 5, type=int)
    problems: list[str] = []
    if rig_arg is not None and rig_arg not in STANDS:
        problems.append(f'нет такого стенда: {rig_arg}')
    if mode_arg is not None and mode_arg not in MODES:
        problems.append(f'нет такого режима: {mode_arg}')
    if not 1 <= limit <= 50:
        problems.append(f'limit вне [1, 50]: {limit}')
    if problems:
        return jsonify(error='фильтры не проходят контракт',
                       problems=sorted(problems)), 400
    items, total = filtered_runs(rig_arg, mode_arg, limit)
    resp = make_response(jsonify(
        items=items, count=len(items), total=total,
        applied_filters={'rig': rig_arg, 'mode': mode_arg, 'limit': limit}))
    resp.headers['X-Total-Count'] = str(total)
    return resp, 200


@api.get('/runs/<string:run_id>')
def one_run(run_id: str) -> tuple[Response, int]:
    """GET /api/runs/<run_id>: ресурс найден — 200, иначе 404."""
    payload = run_payload(run_id)
    if not payload:
        return jsonify(error='прогон не найден', run_id=run_id), 404
    return jsonify(payload), 200


@api.post('/predict')
def predict() -> tuple[Response, int]:
    """POST /api/predict: 415 — формат, 400 — тело, 200 — предсказание."""
    if not request.is_json:
        return jsonify(error='ждём application/json',
                       got=request.content_type), 415
    problems = validate(request.get_json(silent=True))
    if problems:
        return jsonify(error='тело не проходит контракт',
                       problems=problems), 400
    body = request.get_json()
    return jsonify(quality=predict_row(body['temperature_c'],
                                       body['latency_ms']),
                   coefficients=COEFFICIENTS,
                   model_version='linreg-1'), 200


@api.get('/summary')
def summary() -> tuple[Response, int]:
    """GET /api/summary: сводка по стендам и коэффициенты модели."""
    resp = jsonify(rigs=aggregate_rigs(), model=COEFFICIENTS)
    resp.headers['X-Total-Count'] = str(len(df))
    return resp, 200


@api.post('/runs')
def create_run() -> tuple[Response, int] | Response:
    """POST /api/runs: черновик прогона, 201 и заголовок Location."""
    if not request.is_json:
        return jsonify(error='ждём application/json'), 415
    body = request.get_json(silent=True) or {}
    problems = validate(body)
    if problems:
        return jsonify(error='тело не проходит контракт',
                       problems=problems), 400
    run = {'run_id': f'N{len(DRAFT):03d}', **body,
           'quality': predict_row(body['temperature_c'],
                                  body['latency_ms'])}
    DRAFT.append(run)
    resp = jsonify(run)
    resp.status_code = 201
    resp.headers['Location'] = url_for('api.one_run', run_id=run['run_id'])
    return resp


# ---------------------------------------------------------------------------
# Контракт OpenAPI 3.1 и страница документации
# ---------------------------------------------------------------------------
SPEC = {
    'openapi': '3.1.0',
    'info': {'title': 'Сервис журнала прогонов', 'version': '1.0'},
    'paths': {
        '/api/runs': {
            'get': {'summary': 'список худших прогонов',
                    'parameters': [
                        {'name': 'limit', 'in': 'query',
                         'schema': {'type': 'integer', 'minimum': 1,
                                    'maximum': 50}},
                        {'name': 'rig', 'in': 'query',
                         'schema': {'type': 'string', 'enum': STANDS}},
                        {'name': 'mode', 'in': 'query',
                         'schema': {'type': 'string', 'enum': MODES}}],
                    'responses': {'200': {'description': 'ok'},
                                  '400': {'description': 'фильтры'}}},
            'post': {'summary': 'создать черновик прогона',
                     'requestBody': {
                         'required': True,
                         'content': {'application/json': {'schema': {
                             '$ref': '#/components/schemas/PredictIn'}}}},
                     'responses': {'201': {'description': 'created'},
                                   '400': {'description': 'тело'},
                                   '415': {'description': 'формат'}}}},
        '/api/runs/{run_id}': {
            'get': {'summary': 'один прогон',
                    'parameters': [{'name': 'run_id', 'in': 'path',
                                    'required': True,
                                    'schema': {'type': 'string'}}],
                    'responses': {'200': {'description': 'ok'},
                                  '404': {'description': 'нет ресурса'}}}},
        '/api/predict': {
            'post': {'summary': 'предсказание качества',
                     'requestBody': {
                         'required': True,
                         'content': {'application/json': {'schema': {
                             '$ref': '#/components/schemas/PredictIn'}}}},
                     'responses': {'200': {'description': 'ok'},
                                   '400': {'description': 'тело'},
                                   '415': {'description': 'формат'}}}},
        '/api/summary': {
            'get': {'summary': 'сводка по стендам',
                    'responses': {'200': {'description': 'ok'}}}},
    },
    'components': {'schemas': {'PredictIn': {
        'type': 'object',
        'required': list(BOUNDS),
        'additionalProperties': False,
        'properties': {name: {'type': 'number',
                              'minimum': low, 'maximum': high}
                       for name, (low, high) in BOUNDS.items()}}}},
}

DOCS_PAGE = "\n".join([
    '<h1>Контракт {{ title }}</h1>',
    '<ul>{% for row in rows %}<li>{{ row }}</li>{% endfor %}</ul>',
])


def docs_rows() -> list[str]:
    """Строки HTML-выжимки: метод, путь и коды ответов."""
    return [f'{method.upper():5s} {path:22s} -> '
            f'{", ".join(sorted(ops["responses"]))}'
            for path, methods in SPEC['paths'].items()
            for method, ops in methods.items()]


# ---------------------------------------------------------------------------
# Фабрика приложения
# ---------------------------------------------------------------------------
def create_app(config: dict | None = None) -> Flask:
    """Точка сборки: Blueprint, страницы, контракт и JSON-контур ошибок."""
    app = Flask(__name__, template_folder='templates')
    if config:
        app.config.update(config)
    secret = os.environ.get('APP_SECRET_KEY')
    if secret:
        app.config['SECRET_KEY'] = secret

    app.register_blueprint(api)

    @app.get('/dashboard')
    def dashboard() -> str:
        """HTML-страница: фильтр по стенду и худшие прогоны выборки."""
        rig_arg = request.args.get('rig')
        limit = request.args.get('limit', 5, type=int)
        limit = max(1, min(limit, 10))
        if rig_arg:
            part = df.loc[df['rig'] == rig_arg]
            rows = [row_to_dict(row)
                    for row in part.nsmallest(limit, 'quality').itertuples()]
        else:
            rows = summarize(limit)
        return render_template('dashboard.html', rig=rig_arg or 'все',
                               rigs=STANDS, total=len(df), rows=rows)

    @app.get('/openapi.json')
    def openapi_json() -> tuple[Response, int]:
        """Машиночитаемая форма контракта."""
        return jsonify(SPEC), 200

    @app.get('/docs')
    def docs() -> str:
        """HTML-выжимка: путь, метод и коды ответов."""
        return render_template_string(DOCS_PAGE, title=SPEC['info']['title'],
                                      rows=docs_rows())

    @app.errorhandler(404)
    def not_found(error):
        """Неизвестный маршрут: JSON вместо HTML-страницы."""
        return jsonify(error='маршрут не существует', code=404,
                       path=request.path), 404

    @app.errorhandler(405)
    def method_not_allowed(error):
        """Неверный метод: JSON и обязательный заголовок Allow."""
        resp = jsonify(error='метод не разрешён', code=405, path=request.path)
        resp.status_code = 405
        allowed = sorted(getattr(error, 'valid_methods', None) or ())
        if allowed:
            resp.headers['Allow'] = ', '.join(allowed)
        return resp

    @app.errorhandler(500)
    def internal(error):
        """Внутренний сбой: общий ответ без текста исключения."""
        return jsonify(error='внутренняя ошибка сервиса', code=500,
                       path=request.path), 500

    return app


def normalize(rule: str) -> str:
    """Flask <string:run_id> -> OpenAPI {run_id}."""
    return re.sub(r'<(?:[^:>]+:)?([^>]+)>', r'{\1}', rule)


if __name__ == '__main__':
    create_app().run(debug=False)
