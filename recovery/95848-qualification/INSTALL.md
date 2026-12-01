# Инженерная установка Соболя 5 · 95848bec

Кандидат Handoff 2 для Linux x86-64 с совместимой glibc. Независимый получатель установил этот комплект и запустил Office и native MCP. Штатный gate присвоил LIFE-01 статус PASS. Общее решение по выпуску — HOLD. [Приёмка на чистом узле](https://github.com/dimkk/sobol5/actions/runs/46578259232/job/142410416174) · [Решение по выпуску](https://github.com/dimkk/sobol5/actions/runs/46578259232/job/142414320333)

| Содержимое | Постоянный GitHub asset ID | SHA-256 исходного ZIP |
| --- | ---: | --- |
| Комплект Linux, распаковщик и инструкция | 815882209 | `8bd49b2412e9867b90ef18b3da3442ecd28994cf418aa6fa5728ce47d70c657c` |
| Локальный исполнитель OCI | 815880236 | `9ca70a15fe4e998e1eeca21c2be49f455b77102350279aab4ee309d9b73d16c1` |
| Замороженный предмет приёмки | 815879582 | `10a495d44865afce9517f5461c5e87ba19fe5a84982b017a1690ceed6e09da70` |

Исходные байты доступны владельцу и участникам с правом чтения неопубликованного черновика `464309140`. Сохранённый индекс `815883688` имеет SHA-256 `3c9fde6d2855722ab205cfff2b0ed1b0a794c5cdf672a2d5cef708f3f72aca5e`. Каждый asset повторно скачан и проверен. [Протокол обратного скачивания](https://github.com/dimkk/sobol5/actions/runs/46580583469/job/142414667237)

## Получение и офлайн-проверка

Для скачивания нужны GitHub CLI с доступом к черновику и `unzip`. После скачивания на инженерном Linux-узле нужны Python с SQLite и Git. Для восстановления образа исполнителя нужен rootless Podman. Команды создают новый приватный рабочий каталог.

```bash
set -euo pipefail
umask 077
stage=$(mktemp -d)
cd "$stage"
repo=dimkk/sobol5
gh api -H 'Accept: application/octet-stream' "repos/$repo/releases/assets/815882209" > runtime.zip
gh api -H 'Accept: application/octet-stream' "repos/$repo/releases/assets/815880236" > worker.zip

sha256sum --check --strict <<'SHA'
8bd49b2412e9867b90ef18b3da3442ecd28994cf418aa6fa5728ce47d70c657c  runtime.zip
9ca70a15fe4e998e1eeca21c2be49f455b77102350279aab4ee309d9b73d16c1  worker.zip
SHA

unzip -p runtime.zip extract_kit.py > extract_kit.py
unzip -p runtime.zip sobol-engineering-linux-x64.tar.gz > sobol-engineering-linux-x64.tar.gz
unzip -p worker.zip worker.oci.tar > worker.oci.tar
sha256sum --check --strict <<'SHA'
db248f033888639db3ed77d95cf2a578b673747346ac20a2d2b3e6a7622738e6  extract_kit.py
a12998dc158caccf9359c658df367a92c7c2cb753b4c991831c840a493e35dcc  sobol-engineering-linux-x64.tar.gz
dd556c6f566512b78e4a4e04c21b8c8a39df3731c546ae5fe8a5689e1a5083c1  worker.oci.tar
SHA

generation=e7fb4adc616fbd418cd82eb0adc334da99182598bf167e1ab971ab8cbf158d7d
runtime=a12998dc158caccf9359c658df367a92c7c2cb753b4c991831c840a493e35dcc
oci=dd556c6f566512b78e4a4e04c21b8c8a39df3731c546ae5fe8a5689e1a5083c1
python3 -I extract_kit.py extract sobol-engineering-linux-x64.tar.gz "$runtime" "$stage/kit"
cd "$stage/kit"
ops=platform/greenfield/ops/recovery
python3 -I "$ops/verify_toolkit.py" generation --expect "$generation"
python3 -B "$ops/runtime_generation.py" health generation --expect "$generation"
python3 -B "$ops/worker_image.py" verify "$stage/worker.oci.tar" --expect "$oci"
```

## Отдельная инженерная установка

Из того же каталога запускается штатный селектор с новым приватным installation home. Он удерживает блокировку выбранного поколения и открывает T3 на loopback. Для остановки используйте Ctrl+C.

```bash
install_dir="$stage/install"
python3 -B "$ops/runtime_switch.py" init "$install_dir"
python3 -B "$ops/runtime_switch.py" select "$install_dir" generation --epoch 0 --expect "$generation"
python3 -B "$ops/runtime_switch.py" serve "$install_dir" --epoch 1 --expect "$generation"
```

Полный регламент включает восстановление OCI в отдельное хранилище, процедуру обновления и требования к хосту. [Штатная инструкция этого коммита](https://github.com/dimkk/sobol5/blob/95848bec8f3e38d76b20ff16d72361549fc725e3/platform/greenfield/ops/recovery/OFFLINE-KIT.md) · [Идентичность сборки](state.json)
