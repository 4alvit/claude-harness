# Установка: Claude native, FCC и необязательные компоненты

[README на русском](../../../README.ru.md) · [Эксплуатация](OPERATIONS.md) ·
[English: native](../../NATIVE_CLAUDE.md) · [English: FCC](../../INSTALLATION.md)

Это практическое русское руководство, а не построчный перевод всех справочников.
Канонические технические требования поддерживаются в английских документах.
Команды, имена параметров и идентификаторы API не переводятся.
Перед выполнением замените примерные пути существующими каталогами своей машины.

## Выберите одну установку

**Только Claude CLI:** используйте `claude-native`. Координатор Claude запускает
другие процессы Claude на той же macOS или Linux. FCC, OpenCode, agy, Ollama,
Node и Workbench не нужны для работы с репозиторием. Нужны Git, авторизованный
Claude Code и Python: 3.13+ на macOS, 3.11+ на Linux. Python должен поддерживать
проверяемые `waitid`/`WNOWAIT` и связанные функции безопасного завершения процессов.

**Маршруты FCC:** полный проверенный вариант рассчитан на Apple Silicon macOS,
Python ровно 3.14.10, FCC 6.19.81, Claude Code 2.1.267; для рабочего стола —
Peekaboo 4.5.0. Совпадение версий не заменяет проверку отпечатков исходников.
[Подробные зависимости](../../INSTALLATION.md#supported-and-reviewed-fcc-environment).

Не меняйте режим существующего общего пула простым редактированием JSON.
У другого backend/auth/root/interpreter должна быть отдельная конфигурация
и отдельный каталог состояния. Действующие задания и их история сохраняются.

## Установка native на macOS или Linux

Проверьте зависимости из того терминала, где будет работать координатор:

```bash
python3 --version
git --version
claude --version
claude auth status --json
```

Если Claude не установлен, используйте ссылку на официальный установщик
в [native-руководстве](../../NATIVE_CLAUDE.md#fresh-installation).
При необходимости выполните `claude auth login` и авторизуйтесь самостоятельно.
Нативный установщик Claude не требует npm.

Клонируйте приватный репозиторий в незанятый каталог:

```bash
git clone git@github.com:4alvit/claude-harness.git "$HOME/claude-harness"
cd "$HOME/claude-harness"
python3 -m venv .venv
. .venv/bin/activate
python3 bin/setup --backend claude-native --auth subscription --profile workspace
python3 bin/doctor --profile workspace
```

В новом терминале снова выполните `cd "$HOME/claude-harness"` и
`. .venv/bin/activate`. Виртуальное окружение создаётся тем Python, которым его
запустили: оно не превращает старый Python в новую версию. Не устанавливайте
`requirements-test.txt` в минимальную production-установку native: там есть
FCC и зависимости полного набора тестов.

Setup сохраняет выбор в приватном `.state/installation.json`. Он не устанавливает
модель, не запускает FCC-прокси и не меняет аккаунт Claude. `subscription`
использует существующий вход Claude, `api` — отдельный явно настроенный режим
Anthropic API. Первый не должен незаметно переключаться на платный API;
второй не возвращается автоматически к подписке. Модели native: `sonnet`,
`opus`, `haiku` и допускаемые точные `claude-*` ID. Это не гарантия доступности
конкретной модели вашему аккаунту. [Авторизация](../../NATIVE_CLAUDE.md#authentication-and-model-selection).

## Первый проверяемый запуск

Сначала проверьте построение команды без вызова модели:

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly and identify its source. State that you read documentation and did not test installation.'
```

Уберите `--dry-run` для реального запуска. Сохраните возвращённый ID и сравните
цитату с README. Файл `.runs/<run-id>/result.json` должен соответствовать реальным
вызовам, а модель не должна приписывать себе тест установки. `doctor` и
`--dry-run` подтверждают предварительные условия и построение запуска, но
не успешный ответ модели. Пример уже ограничивает время, число ходов и инструменты.

## Подключите Claude как координатор

Укажите существующий каталог своих проектов. Выполняйте команды из установки
harness с активным виртуальным окружением:

```bash
native_projects="$HOME/projects"
native_parent_config="$PWD/.state/native-parent.mcp.json"
test -d "$native_projects"
python3 bin/coordinator-config --client claude \
  --backend claude-native --auth subscription \
  --allow-root "$native_projects" --max-running 2 \
  --state-dir "$PWD/.state/coordinator-native" --output "$native_parent_config"
cd "$native_projects"
claude --strict-mcp-config --mcp-config "$native_parent_config"
```

Генератор откажется перезаписать существующий файл. Для следующего сеанса повторите
последнюю команду с сохранённым абсолютным путём. Подключение всё ещё называется
`fcc-harness` по историческим причинам; это не зависимость от FCC.

Попросите координатора вызвать `harness_capabilities` с `topic: "summary"`
и `topic: "models"`. Проверьте `execution.backend: "claude-native"` и модели Claude.
Начните с двух исполнителей, учитывая общую квоту аккаунта. Они запускаются
на той же машине под тем же пользователем. Рабочие сессии не получают инструменты
координатора и не наследуют всю его переписку.

Точные JSON-запросы, идемпотентность, ожидание и отмена описаны в
[примере делегирования](../../NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions).
Параметры backend/auth — политика хоста, а не поля задания от модели.

## Установка FCC

Сначала выполните [каноническую инструкцию](../../INSTALLATION.md): разрешённый
Git-доступ, точный Python/FCC, Claude CLI, учётные данные и зависимости нужных
возможностей. Для уже подготовленного окружения:

```bash
cd "$HOME/victron/claude-harness"
bin/setup
bin/proxy start
bin/models list
bin/doctor --profile workspace --model north
bin/harness run --profile workspace --model north --workdir "$PWD" \
  --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md and quote one complete sentence exactly. Do not claim to have tested installation.'
```

Обычный прокси слушает `127.0.0.1:18082`. Выбранная облачная модель проходит
проверку текущего каталога и нулевой цены, но может вернуть ограничение квоты
или ошибку провайдера. Сохранённые резервные маршруты FCC не включаются.
Для визуальных задач выбирайте доступную проверенную модель с нужными
возможностями; не переносите исторические результаты в сегодняшнюю проверку.

## Необязательные компоненты

**Workbench:** локальный интерфейс требует tmux и Node/npm. Инструкции
[для native](../../WORKBENCH.md#claude-only-installation-macos-or-linux)
и [для FCC](../../WORKBENCH.md#install-on-macos-fcc-and-additional-providers)
описывают конфигурацию, сборку и запуск. Он не обязателен для CLI/MCP.
Языки интерфейса и область перевода — в [INTERNATIONALIZATION.md](../../INTERNATIONALIZATION.md).

**Локальная модель:** [LOCAL_MODELS.md](../../LOCAL_MODELS.md) описывает отдельный
FCC-маршрут с Ollama на Apple Silicon, закреплённую модель, Metal и команды
`bin/local-model install`, `start`, `stop`, `uninstall`.
Она не устанавливается вместе с native и не включается автоматически при потере
интернета. Обычный `start` не должен скачивать заново удалённые веса.

**OmniRoute:** это отдельный экспериментальный шлюз, а не обязательный сервис.
При сетевых различиях между агентом и вашим терминалом запустите из установки:

```bash
bash scripts/install-gateway-direct.sh
```

DIRECT означает отсутствие прокси. Обёртка очищает переменные HTTP-прокси,
использует приватную конфигурацию npm и сохраняет логи в
`.state/gateway-pilot/terminal-runs/`. Строка `--proxy=direct` не является
допустимым URL прокси npm; предупреждение о ней не подтверждает выбор отдельного
режима npm. Обёртка не меняет глобальные параметры.

Успех означает сборку закреплённого исходника и синтетическую проверку транспорта,
а не готовность реального провайдера или качество его ответов. Ключи не импортируются,
постоянный шлюз и локальная модель не запускаются. Подключение реального шлюза
выполняйте по [полному руководству](../../MODEL_ROUTING.md).

Для одной сборки без временного проверочного шлюза используйте
`bash scripts/install-gateway-direct.sh --install-only`. Это не означает,
что синтетические проверки пройдены. Позже выполните `--check-only` для проверки
уже собранной версии без npm и повторной сборки. В каталоге запуска сохраняются
`terminal.log`, `exit-code`, `result.json` и JSON выполненных этапов.
В `result.json` поле `live_model_accepted` остаётся `false`: реального провайдера
этот скрипт не принимает. Ошибка сохранения необходимых записей также считается
неуспехом.

После прерванной начальной загрузки допускается продолжение только пустого
каталога, принадлежащего установщику, с ожидаемыми origin и закреплённой версией.
Неожиданные файлы и Git-метаданные сохраняются с отказом от автоматического
сброса. Сначала изучите логи и запись ошибки, не удаляйте каталог вслепую.

**REA, браузер, офисные документы и сервисы:** устанавливайте зависимости только
нужного профиля. Они не появляются из-за выбора языка документации или установки
минимального native. [Каталог инструкций](../../INDEX.md).

## Обновление и перенос

Не копируйте на другую машину чужие ключи, `.state`, `.runs` и сгенерированные
абсолютные пути. Создайте новую конфигурацию, авторизуйте эту машину и выполните
реальный ограниченный тест.

Для действующей установки сначала остановите новые задания, дождитесь завершения
или явно отмените текущие, отключите всех родителей общего пула и проверьте,
что старые серверы завершились. Затем следуйте процедуре резервного копирования,
обновления, setup и восстановления сервисов. Перезаподключите каждого родителя
и проверьте runtime именно из его сеанса.

Используйте [native-процедуру](../../NATIVE_CLAUDE.md#update-or-move-a-native-installation)
либо [общую процедуру](../../INSTALLATION.md#upgrade-an-existing-installation).
Слияние PR не обновляет уже запущенные процессы. Перед публикацией изучите
[правила подписанных коммитов и CI](../../DEVELOPMENT.md).
