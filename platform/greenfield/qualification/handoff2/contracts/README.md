# HANDOFF 2 — полноценное приложение, Office и MCP

Основной документ: HANDOFF_2_ASTRA_ULTRA_APPLICATION_OFFICE_MCP.md.
Google Doc: https://docs.google.com/document/d/1eETMbtc5eRebK8GGOf7nx5h29R_3OmaWDhThWn6t5os
Папка исследования: https://drive.google.com/drive/folders/1jgc_q26nvA8dq-o1Y6kpJ_2HZ3trlwEn
Программа: https://github.com/dimkk/sobol5/issues/11

Этот комплект передаётся Astra Ultra для реализации текущего полноценного приложения. Firewall/crypto implementation исключены. Future-ссылки в общих документах и7next-строк traceability являются разграничением следующей поставки, не задачами этого handoff; отдельный firewall-next пакет сюда не включён.

В комплекте: архитектура приложения и T3 source audit;7Office документов; nativeMCP каталог36операций и JSON schemas;8экранов HTML/PDF/PNG; deterministic organization fixture/E2E-01/02/03;80test definitions; CI/release/quality gates; independent design reviews; source/update/correction evidence.

Первый шаг — короткий delta latestissue11/PR17/locks, затем первый real native vertical slice. Завершение — работающий установленный distribution и все обязательные QG/E2E, а не scaffolding.

Проверки проекта:47request/39response/59negative/42native-wire/29parity vectors;61wireframe QAchecks; независимое design review. Product runtime данногоOffice/MCP проекта NOT_RUN,paidinference0. Существующий hostednativeCI5dab отдельный evidence, не acceptance будущегоUI/toolkit.

Design validation: python contracts/validate_contracts.py (Python3.12+,jsonschema4.26.0); validator не переписывает goldenexpected digests. HTML wireframe offline, безAPI/modelcalls. Fixture JSON — definition, actual full runtime harness требуется реализовать.

MANIFEST.json и FILES.sha256 фиксируют bytes. Zip manifest не включает сам себя; внешняя публикационная квитанция хранится отдельно. Это implementation package, не бинарный релизСоболя.
