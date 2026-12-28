# Local AI Manga Panel Markup & Guided View Preview

Локальный офлайн-инструмент для разметки кадров манги в `.cbz`-архивах с помощью
`ragavsachdeva/magi` (лучшее качество на RTX 3070+) или `deepghs/manga109_yolo` (сверхбыстрый).
ML-зависимости живут в отдельном `.venv-ml` и не попадают в Docker-образ сервера.

## 1. Установка окружения (Windows + RTX 3070)

```powershell
uv venv .venv-ml --python 3.12
uv pip install --python .venv-ml\Scripts\python.exe torch torchvision --index-url https://download.pytorch.org/whl/cu124
uv pip install --python .venv-ml\Scripts\python.exe -r tools\manga_panels\requirements-ml.txt
```

## 2. Быстрый тест на первых 25 страницах + интерактивный превью

```powershell
.venv-ml\Scripts\python.exe -m tools.manga_panels generate `
  "C:\path\to\3595--kimetsu-no-yaiba.cbz" `
  -o tools\manga_panels\output\kimetsu-sample.panels.json `
  --limit 25 `
  --preview-dir tools\manga_panels\output\preview-kimetsu
```

Открой `tools\manga_panels\output\preview-kimetsu\index.html` в браузере:
- **«✨ Плавная манга»** — реальная анимированная камера от кадра к кадру с затемнением фона.
- **«🔍 Сетка кадров (Debug)»** — пронумерованные рамки и маршрут порядка чтения (`1 → 2 → 3…`).

## 3. Полный прогон всего тайтла (с автосохранением прогресса)

```powershell
.venv-ml\Scripts\python.exe -m tools.manga_panels generate `
  "C:\path\to\3595--kimetsu-no-yaiba.cbz" `
  -o tools\manga_panels\output\3595--kimetsu-no-yaiba.panels.json `
  --batch-size 4 `
  --preview-dir tools\manga_panels\output\preview-kimetsu-full `
  --preview-pages 30
```

Если прервать процесс (`Ctrl+C`), повторный запуск автоматически продолжит с последнего чекпоинта.
