# Границы сервиса

```mermaid
flowchart LR
  UI[React] --> HTTP[FastAPI]
  HTTP --> UC[Сценарии]
  Worker[Обработчик] --> UC
  UC --> Rules[Домен]
  UC --> Ports[Протоколы]
  PG[PostgreSQL] -.-> Ports
  Ranker[Инференс] -.-> Ports
  Solver[Целочисленная модель] -.-> Ports
  Bucket[S3] -.-> Ports
  Connector[1С] --> HTTP
```

Контракты потребителя находятся в [ports.py](../procurement/service/ports.py). Внешний вход проверяет [схема](../procurement/transport/commands.py), доменные объекты неизменяемы. Внутренние суммы имеют тип Decimal. Перед любой записью перепроверяются права в контексте организации.

```mermaid
sequenceDiagram
  participant B as Закупщик
  participant C as CalculateCart
  participant P as PostgreSQL
  participant S as CartSolver
  B->>C: Calculation
  C->>P: T1 проверка полномочий, снимок, пары
  P-->>C: Snapshot, tuple Pair, COMMIT
  C->>S: Допущенные пары, ограничения, причины исключений
  S-->>C: Scenario
  C->>P: T2 сравнить ревизию под блокировкой
  alt актуальная
    P-->>C: Запись сценария и события, COMMIT
  else устарела
    P-->>C: ROLLBACK, конфликт с изменениями
  end
```

ApproveScenario в одной транзакции проверяет полномочия, разделение ролей, текущую версию и выбор, доступность всех строк и лимит. При несовпадении меняется только ответ. Повтор утверждённого выбора не создаёт вторую запись. Архитектурный тест обходит импорты AST и отдельно вносит запрещённый импорт в изолированное выражение.
