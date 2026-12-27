# Проверяемые запросы v1

Запросы ниже описывают разные моменты работы. Номер ревизии выдаёт сервер, он меняется после подключения прайса и после решений эксперта. Подставляйте текущие значения из `GET /v1/requests/17`. Тестовые идентификаторы, сроки и названия демонстрируют формат. При входе и отправке из браузера cookie передаётся автоматически в пределах того же источника.

## Прайс

Загрузите [прайс Б](../../examples/b.csv) как поле file в POST /v1/files. После ответа 201 сверьте digest, имя листа и заголовки. В примере указан SHA-256 исходных байтов файла из Git. Замените file_id на id из ответа. Надбавка за доставку равна нулю, цена уже включает налог. Даты замените на сроки предложения.

```http
POST /v1/imports HTTP/1.1
Content-Type: application/json
X-Procurement: 1

{"request_id":"17","revision":2,"file_id":"P2","digest":"5cf77adf7db071322b96f1cd58feec6d721fcccfccc821396117ae9da0000d4e","layout":{"sheet":"CSV","header":1,"mapping":{"sku":0,"name":1,"pack":2,"price":3,"stock":4}},"terms":{"supplier":"Б","valid":"2030-01-31","arrival":"2030-01-27","freight":{"amount":"0.00","currency":"RUB"},"included":true,"vat":0,"currency":"RUB","order_min":"0.00"}}
```

Ответ 202 содержит job и report. Следите за полями state, processed и errors по адресу report. Запись поставщика войдёт в снимок лишь при успешном завершении. Повторный запуск с изменившейся шапкой требует сверки и accept_changes.

## Сопоставление

```http
POST /v1/matches HTTP/1.1
Content-Type: application/json
X-Procurement: 1

{"request_id":"17","revision":4,"code":"M8-40"}
```

Ответ 200 содержит строку line, предложения в pairs, оценённую версию model и режим mode. В evidence.rows поле original содержит значения исходной строки, layout.mapping привязывает их к параметрам, ordinal указывает номер строки. Для отказа смотрите pairs[].verdict и reason. Предложения с несовпадающей прочностью остаются в карточке. К расчёту допускаются проверенные пары.

## Решение и утверждение

```http
POST /v1/scenarios HTTP/1.1
Content-Type: application/json
X-Procurement: 1

{"request_id":"17","revision":6,"key":"S8","policy":{"tolerance":5,"split":false,"penalty":"0.00","objective":"cost","seconds":15}}
```

После 202 и успешного задания сверьте сценарий в workspace, включая статус, остаток, штраф, недостающие строки и границу оптимальности. На учебном примере при 5% пять упаковок по 250 дают 1 250 штук.

```http
POST /v1/submissions HTTP/1.1
Content-Type: application/json
X-Procurement: 1

{"request_id":"17","revision":6,"scenario":"S8","comment":"Доставка включена. 50 лишних штук в пределах допуска."}
```

Ожидание согласования выражено состоянием pending. Следующий запрос сделайте в сеансе руководителя, проверив версию и его полномочия.

```http
POST /v1/approvals HTTP/1.1
Content-Type: application/json
X-Procurement: 1

{"request_id":"17","revision":6,"scenario":"S8","comment":"Цена и условия проверены","approve":true}
```

После approved бухгалтер выбирает [канал передачи и сверяет квитанцию](exchange.md). При конфликте повторное согласование требует свежих значений и нового решения руководителя.
