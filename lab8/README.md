# Лабораторная работа № 8. Веб-API на Flask

REST-API поверх журнала натурного эксперимента: 1200 прогонов, стенды
A/B/C, режимы baseline/tuning/stress и линейная модель качества.

## Данные и модель

- признаки: `temperature_c`, `latency_ms`;
- коэффициенты: `{'temperature_c': -0.427, 'latency_ms': -0.124, 'intercept': 125.52}`;
- контрольное предсказание `predict_row(62.0, 20.0)`:
  96.56.

## Контракт

| Метод | Путь | Успех | Ошибки |
| --- | --- | --- | --- |
| GET | /api/runs | 200 | 400 |
| GET | /api/runs/{run_id} | 200 | 404 |
| POST | /api/runs | 201 + Location | 400, 415 |
| POST | /api/predict | 200 | 400, 415, 405 |
| GET | /api/summary | 200 | — |

### Параметры `GET /api/runs`

- `rig` — `A`, `B`, `C`;
- `mode` — `baseline`, `tuning`, `stress`;
- `limit` — целое в `[1, 50]`, по умолчанию 5.

### Тело `POST /api/predict` и `POST /api/runs`

Схема `PredictIn`:

```json
{
  "temperature_c": 62.0,
  "latency_ms": 20.0
}
```

`temperature_c` — число в `[40.0, 100.0]`, `latency_ms` — число в
`[1.0, 200.0]`; неизвестные поля запрещены.

## Тест

- маршрутов в `url_map` (итоговый тест ноутбука): 6;
- распределение кодов: {200: 5, 201: 1, 400: 1, 404: 2, 405: 2, 415: 1};
- предсказание эндпоинта: 96.56;
- прямой вызов `predict_row`: 96.56;
- семена: `default_rng(42)`.

## Реализация

В заданиях 11–20 ноутбука маршруты собираются в реестр `ROUTES`, а
`create_app()` создаёт свежий `Blueprint('api')` при каждом вызове:
Flask 3 запрещает изменять Blueprint после первой регистрации, а задания
последовательно добавляют маршруты. В `runs_api.py` Blueprint объявлен
целиком до `create_app()`.

## Запуск

```bash
pip install -r requirements.txt
python runs_api.py          # http://127.0.0.1:5000
```

Маршруты: `/api/runs`, `/api/runs/<run_id>`, `/api/predict`,
`/api/summary`, `/dashboard`, `/openapi.json`, `/docs`.

## Окружение

- Python 3.14.0
- Flask 3.1.3
- NumPy 2.5.3
- pandas 3.0.6
- scikit-learn 1.9.1

## Файлы

- `lab8_flask_api.ipynb` — решённый ноутбук;
- `runs_api.py` — приложение, Blueprint и слой сервиса;
- `templates/dashboard.html` — HTML-дашборд;
- `openapi.json` — контракт OpenAPI 3.1;
- `README.md` — этот файл.
