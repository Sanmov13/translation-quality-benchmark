# Корпус и командная строка

Работайте в корне репозитория на Windows с Python 3.11. Для интерфейса и CLI используется одно окружение приложения. Создайте его и настройте config.toml по [README](README.md). Если конфигурация создана раньше, перенесите в неё раздел `[comet_reference]` из config.example.toml. Окружения метрик устанавливаются отдельно.

## Подготовка Word

```powershell
.\.venv\Scripts\python.exe scripts/corpus_template.py
```

В templates появятся две таблицы Word. Скрипт не перезаписывает файлы. Заполните пустую строку и добавьте следующие. Оставьте в документе одну таблицу без объединённых ячеек и внешнего текста. Можно также передать CSV в UTF-8 или первый лист XLSX с текстовыми ячейками.

- **corpus.docx** содержит id, en, ru, tr. В каждой строке один стабильный ID и утверждённые версии одного сегмента. Для ru-en оригинал берётся из ru, эталон из en. Сравните смысл строк перед утверждением корпуса. Для других языков добавьте столбцы с соответствующими кодами.
- **translations.docx** содержит id, source, reference и по одному столбцу на модель. Один файл соответствует одному направлению. Названия моделей должны совпадать между файлами. Удалите лишние столбцы. Пустые переводы, пропуски эталонов и дубликаты ID блокируют оценку.

В интерфейсе включите «Корпус с эталонами». Для получения переводов выберите направления и загрузите corpus.docx. Для готовых переводов выберите направление и загрузите соответствующую таблицу translations.docx. Для единого итога по нескольким готовым файлам используйте команду score.

## Запуск

Команды ниже выполняются из папки проекта.

```powershell
.\.venv\Scripts\python.exe cli.py check corpus.docx
.\.venv\Scripts\python.exe cli.py score ru-en=ru-en.docx en-ru=en-ru.csv --with-comet
.\.venv\Scripts\python.exe cli.py run corpus.docx --models "Model A" "Model B" --disable-reasoning
```

check проверяет структуру и выдаёт хеш и число строк. score оценивает готовые файлы локально. run без флага отправки показывает план и не вызывает API. По умолчанию check и run используют все шесть направлений между en, ru и tr. Для поднабора добавьте `--pairs ru-en en-ru`. Индекс считается только по выбранным направлениям. Сравнивайте запуски по одинаковой версии корпуса и методики.

Для получения переводов сохраните подключения в интерфейсе или создайте локальный connections.json. Пример структуры для Responses API с условным адресом и именем модели приведён ниже.

```json
{"version":1,"connections":[{"id":"model-a","name":"Model A","model":"MODEL_ID","protocol":"responses","url":"https://example.invalid/v1/responses","auth":"bearer"}]}
```

Подставьте свой адрес и модель. Для другого файла используйте `--connections путь`. Поддерживаются hf, chat, completions и responses. См. [настройки API](TRANSLATION_GUIDE.md). Сверьте адреса с владельцем сервера перед вводом ключей. CLI запрашивает ключи без отображения. В автоматизации передавайте их через BENCHMARK_KEY_1, BENCHMARK_KEY_2 и далее по позиции в --models. Не записывайте ключи в JSON или командную строку.

```powershell
.\.venv\Scripts\python.exe cli.py run corpus.docx --pairs ru-en --models "Model A" --disable-reasoning --max-tokens 4096 --timeout 180 --with-comet --send
```

Только --send разрешает проверочные и переводческие запросы. Они могут быть платными. Эталон не включается в запрос перевода. В обратном направлении тот же текст может стать оригиналом. В CLI используется общий промпт из benchmark/corpus.py. В интерфейсе он подставляется автоматически и может быть изменён для всего запуска. --disable-reasoning используется только с совместимыми API.

Основная метрика — MetricX-24 с эталоном. --with-comet дополнительно включает COMET DA. В уже установленном окружении COMET скачайте модель и токенизатор один раз, если их нет в кэше. Выполните следующую команду из папки COMET с её .venv.

```powershell
.\.venv\Scripts\python.exe -c "from huggingface_hub import snapshot_download as get; get('xlm-roberta-large',allow_patterns=['config.json','tokenizer.json','tokenizer_config.json','sentencepiece.bpe.model','special_tokens_map.json']); get('Unbabel/wmt22-comet-da',allow_patterns=['hparams.yaml','checkpoints/model.ckpt'])"
```

Проверьте ревизии моделей в config.toml. Оценка выполняется последовательно на CPU. Вывод CLI — JSON в UTF-8. Код 0 означает успех, ненулевой код означает ошибку или неполный результат. score возвращает ID подробных файлов results/<id>.json. run выводит путь к experiment.json. Открыть эксперимент и выгрузить XLSX можно в режиме получения переводов. Для интерпретации индекса смотрите [методику](METHODOLOGY.md).
