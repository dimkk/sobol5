# Автономная инженерная установка Соболя 5 · dcdc5e6c

Этот комплект запускает T3, OpenCode и Office на отдельном Linux x86‑64. Штатное исходное решение для этой поставки — **HOLD**. Из 146 критериев 48 получили PASS, один NOT_RUN и 97 остались без квитанции. Подтверждены 27 из 77 требований к инвариантам. Более поздние независимые дополнения учитываются отдельно. [Исходный gate](https://github.com/dimkk/sobol5/actions/runs/46586012995/job/142441792431) · [Принятые дополнения](https://github.com/dimkk/sobol5/actions/runs/46596423377/job/142466701749)

## Подготовить на машине с доступом к GitHub

Нужны Git, Python 3.12 и GitHub CLI с доступом владельца к черновику выпуска `464351485`. Выполните команды из корня клона `dimkk/sobol5` на ветке `qualification/h2-dcdc-offline-readback`, содержащей исходный коммит `dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb`. Команда получает семь постоянных файлов через Releases API, проверяет их размер и SHA‑256 и сохраняет штатный ассессор из точного коммита. На автономную машину перенесите весь новый каталог `$transfer`.

~~~bash
set -euo pipefail
umask 077
guide=$PWD/recovery/dcdc-offline
transfer=$(mktemp -d)
install -m 0444 "$guide/readback.py" "$transfer/readback.py"
echo '1206236faf26cdce2420e52e92b31ec3ebbfca2e20121b816d011b03c41f09da  readback.py' |
  (cd "$transfer" && sha256sum --check --strict)
python3 -I "$transfer/readback.py" prepare "$transfer/inputs"
~~~

| Содержимое | Постоянный ID | SHA‑256 |
| --- | ---: | --- |
| Комплект Linux | 816048363 | `51a982339a42c5e3113a3ed43d929c81750c33e0bf28a3b052784b8541974aea` |
| Исполнитель OCI | 816046548 | `9516a9441be8d04ea8e552dc0962daf6655006c8aac6540f5339fe338ed97f35` |
| Замороженный предмет | 816047575 | `346d34570bd3644b03d130ccae76f15bf3c5872e3b0cc52da6a92fcb2417df09` |
| Исходная инженерная оценка | 816070085 | `336e409ce2dc273bf83d9144e95bd0fee8e640582b16a1c6d736b8dbc18d1c16` |
| Три исходных сценария и их исходное сравнение | 816070582 | `2f491ad4e8c3e41473537413ffee04bfa60000d972e4921792ef8353b11371c3` |
| Индекс выпуска | 816049793 | `5ae86285b407dcb47d3d88f0d7292bf476006c9685cd6608e275db0179f30d29` |
| Индекс оценки и четырёх вложенных ZIP | 816070669 | `86f2b85156d934c0faf246f183cba75e56c1acbb115441972c19fd007500317f` |

## Установить и открыть Office

На автономном Linux нужны совместимая glibc, Python 3.12 с SQLite, OpenSSL, Git и свободное место для архивов и распакованного поколения. Для восстановления образа исполнителя нужен rootless Podman. Перейдите в полученный каталог. Выполняйте от обычного пользователя. Обе команды установки создают новые каталоги и завершаются ошибкой, если выбранный путь уже существует.

~~~bash
set -euo pipefail
umask 077
transfer=$PWD
echo '1206236faf26cdce2420e52e92b31ec3ebbfca2e20121b816d011b03c41f09da  readback.py' | sha256sum --check --strict
area=$(mktemp -d)
python3 -I "$transfer/readback.py" install "$transfer/inputs" "$area/engineering"
cd "$area/engineering/kit"
ops=platform/greenfield/ops/recovery
generation=5d0dd830f663b6c0fe655983da7c4711401954a1cbbc8ff941dd89161f6abff5
oci=dcf2214fdf7e33b8c1b002bff7520be5e8f68ad9941bc75cacc6b18b33202ac8
python3 -I "$ops/verify_toolkit.py" generation --expect "$generation"
python3 -B "$ops/runtime_generation.py" health generation --expect "$generation" \
  --owner-tools "$PWD/platform/greenfield/ops/organization"
python3 -B "$ops/worker_image.py" verify "$area/engineering/worker.oci.tar" --expect "$oci"
python3 -B "$ops/runtime_switch.py" init "$area/install"
python3 -B "$ops/runtime_switch.py" select "$area/install" generation --epoch 0 --expect "$generation"
python3 -B "$ops/runtime_switch.py" serve "$area/install" --epoch 1 --expect "$generation" --port 3773
~~~

Откройте **http://127.0.0.1:3773/office** на этой машине и пройдите штатное сопряжение T3 для своего пользователя. Селектор удерживает выбранное поколение до остановки через Ctrl+C. Для восстановления проверенного OCI в новый приватный rootless store выполните в этом же окружении команду `python3 -B "$ops/worker_image.py" restore "$area/engineering/worker.oci.tar" "$area/store" --expect "$oci"`. Для рабочей установки сохраните каталог `$area` и его приватные права. [Регламент именно этой поставки](https://github.com/dimkk/sobol5/blob/dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb/platform/greenfield/ops/recovery/OFFLINE-KIT.md)

## Пересчитать исходную инженерную оценку

На отдельном хосте запустите следующие команды от обычного пользователя внутри сетевого пространства с единственным активным интерфейсом `lo`. На systemd‑хосте точный образец подготовки отдельного пользователя и `PrivateNetwork=yes` есть в штатном `platform/greenfield/ops/recovery/{qualify_delivered.sh,receiver_namespace.sh}` исходного коммита. Проверяющий сверяет справочник тестов и два Git-дерева исходников ассессора с исходным коммитом, выполняет штатную установку, проверяет работоспособность Office, OCI и все четыре вложенных ZIP по постоянному индексу.

~~~bash
set -euo pipefail
umask 077
transfer=$PWD
area=$(mktemp -d)
python3 -I "$transfer/readback.py" verify "$transfer/inputs" "$area/verification"
~~~

Штатный ассессор сверяет подписи и возвращает код `1` для исходного HOLD. Проверяющий сравнивает его полный канонический JSON с исходной оценкой и проверяет код `2` после изменения копии одной фактической квитанции. Итоговый JSON содержит эти два кода, хеши, число подписей и покрытие. Код самого проверяющего `0` означает, что весь протокол воспроизведён. [Исходные тексты штатного ассессора](https://github.com/dimkk/sobol5/blob/dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb/platform/greenfield/ops/release/assess.py)
