# Решения по 83 PR Соболя 5

13 декабря 2026 года. Общая база [dcdc5e6c](https://github.com/dimkk/sobol5/commit/dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb). Публичная вершина [ad4023c8](https://github.com/dimkk/sobol5/commit/ad4023c84c8e4385e67827c0f95a86c27b6349fa). Все позиции переданы без нового слияния. Код доступен по SHA и через `refs/pull/<номер>/head`. Восстанавливая исторический PR, проверяйте SHA до применения. Наличие коммита в истории не гарантирует неизменность функций или успешную квалификацию.

Вершины 51 продуктовой ветки и 24 веток с проверками входят в историю базы. Ещё семь вершин разобраны отдельно ниже. По #123 требуется завершить [квалификацию](https://github.com/dimkk/sobol5/issues/124) и проверить [Home и Office](https://github.com/dimkk/sobol5/issues/125). Ветки сохранены. Для #23 и #34 сохраняется ограничение на перенос в main.

## Отдельные решения

- [#27](https://github.com/dimkk/sobol5/pull/27) — В dcdc5e6c все три файла уже совпадали с этой правкой. Сохранены проверки смены хоста и независимого свидетеля.
- [#29](https://github.com/dimkk/sobol5/pull/29) — Два workflow привязаны к старым ревизиям. Оставлены как история сверки 36 операций. Действующие проверки находятся в общей базе.
- [#30](https://github.com/dimkk/sobol5/pull/30) — Сохранены проверки запроса, идентификатора SQLite и ошибки запуска OpenCode. Прежняя привязка дерева устарела.
- [#34](https://github.com/dimkk/sobol5/pull/34) — Историческое предложение ADR и инвентарь остаются доступны на исходной вершине. Перенос в main не согласован. Это первоисточник для технической передачи, без решения о смене архитектуры.
- [#38](https://github.com/dimkk/sobol5/pull/38) — В experiment_scenario.py общей базы учтены контрольная мутация соседней ветки и сверка записи с SQLite.
- [#85](https://github.com/dimkk/sobol5/pull/85) — Текущие сценарии уже содержат фиксированные страницы и бюджеты, назначения и наблюдения восстановления, continued_repair_ledger.
- [#121](https://github.com/dimkk/sobol5/pull/121) — Разовая обвязка экспорта 31fa28a5. Продуктовое исправление вошло через #120. Старая привязка workflow исключена из поставки.
- [#123](https://github.com/dimkk/sobol5/pull/123) — Самостоятельный кандидат поверх dcdc5e6c. Linux candidate и Native Office renderer завершились с ошибкой. Нет полной независимой приёмки. Не сливать. Обязательства по Home и Office перенесены в #125.

## Версии и проверки

В столбце CI указаны количества успешных, неуспешных и прочих результатов Actions по событию pull_request для точной вершины. Ноль означает отсутствие такого запуска в ответе GitHub. По всем 83 PR список оформленных GitHub reviews пуст. Комментарии и обсуждения сохраняются в PR. У 28 исторических PR SHA базы из карточки отличался от актуальной вершины соответствующей ветки. В таблице приведены значения из карточек.

| PR | SHA вершины | SHA базы PR | Вклад или решение | CI | Запуски с ошибкой |
|---|---|---|---|---|---|
| [#23](https://github.com/dimkk/sobol5/pull/23) | `414d9ca590930600011067be73ae3b915e34279e` | `afe6b59d5e48b510d474b3236394500fd3eaf281` | В базе | 17/1/0 | [46459813188](https://github.com/dimkk/sobol5/actions/runs/46459813188) |
| [#27](https://github.com/dimkk/sobol5/pull/27) | `e83196d6bbbc871d79867b8a65a0598a1576701c` | `b754323900d5e867b1a3f5cb5898dbcf773c9db9` | SUPERSEDED | 0/0/0 | — |
| [#29](https://github.com/dimkk/sobol5/pull/29) | `87f43415060b5274a410f06983044146f4a191b7` | `bd91f9ea4a3f8517346cb87556920fd85e51696b` | EVIDENCE_ONLY | 1/2/0 | [46443282017](https://github.com/dimkk/sobol5/actions/runs/46443282017), [46443282069](https://github.com/dimkk/sobol5/actions/runs/46443282069) |
| [#30](https://github.com/dimkk/sobol5/pull/30) | `f45f8e7527e9b63e93f07f78b55476017ac8c1ac` | `4d1f743309933f741ba3c9d6fcd9bd333f106f7a` | SUPERSEDED | 7/3/0 | [46439450070](https://github.com/dimkk/sobol5/actions/runs/46439450070), [46439449719](https://github.com/dimkk/sobol5/actions/runs/46439449719), [46439449681](https://github.com/dimkk/sobol5/actions/runs/46439449681) |
| [#32](https://github.com/dimkk/sobol5/pull/32) | `cc16478f5b8a999d06823910fdc397a33d7fff6e` | `bbafb822fcbd2756d78c68d291cc17a37b8d921e` | Проверки в базе | 1/1/0 | [46443590686](https://github.com/dimkk/sobol5/actions/runs/46443590686) |
| [#34](https://github.com/dimkk/sobol5/pull/34) | `897b2dd7f2276be784d1b29b0f309d6b948c2fcd` | `afe6b59d5e48b510d474b3236394500fd3eaf281` | KEEP | 1/0/0 | — |
| [#38](https://github.com/dimkk/sobol5/pull/38) | `fb1b342f696977b33c127c77cdcb049468fce2d2` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | SUPERSEDED | 0/0/0 | — |
| [#40](https://github.com/dimkk/sobol5/pull/40) | `b95a4699037959a6be42e0b06e8b74d3669f9dec` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 2/0/0 | — |
| [#41](https://github.com/dimkk/sobol5/pull/41) | `aa2f7740c5c7f410a185c5dd55e6a9294a47072d` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 0/1/0 | [46450997944](https://github.com/dimkk/sobol5/actions/runs/46450997944) |
| [#42](https://github.com/dimkk/sobol5/pull/42) | `ccdf57a3f717a1e623c7b3fcf56b8fdf0928c2d1` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 2/0/0 | — |
| [#44](https://github.com/dimkk/sobol5/pull/44) | `4e81154d962b35260b03347eae424fe50c0e72d6` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 2/0/0 | — |
| [#45](https://github.com/dimkk/sobol5/pull/45) | `3ec62b36844f6edbed99270ff4ee9a1f5631fd4c` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 5/1/0 | [46454416791](https://github.com/dimkk/sobol5/actions/runs/46454416791) |
| [#46](https://github.com/dimkk/sobol5/pull/46) | `afa1b652968c9922f616204800b0e310d8af2c7e` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 2/0/0 | — |
| [#47](https://github.com/dimkk/sobol5/pull/47) | `7a2891c0f1cd5cd4644ebab7ce12308c341743c1` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 6/0/0 | — |
| [#48](https://github.com/dimkk/sobol5/pull/48) | `43f446373f8e9a4a1db1a7e2ae475c8dbc1b2106` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 2/0/0 | — |
| [#50](https://github.com/dimkk/sobol5/pull/50) | `373925972037f070a41a8bddec2b9aae32b61a60` | `f1a0c9d934041001d63cdb82b3634e08fbcbe49c` | Проверки в базе | 2/0/0 | — |
| [#51](https://github.com/dimkk/sobol5/pull/51) | `5e42e3b0c15d41cd01f2a738ac4e56179b277207` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 3/0/0 | — |
| [#52](https://github.com/dimkk/sobol5/pull/52) | `1c447c0d9317856bd6c934995b775c8dcbd7d9d0` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 2/0/0 | — |
| [#53](https://github.com/dimkk/sobol5/pull/53) | `e320aa21707264ac3fda63a5fd663fdb27e76a72` | `10a3b9b3f0e401ea8000680b245389da206618ef` | В базе | 5/0/0 | — |
| [#54](https://github.com/dimkk/sobol5/pull/54) | `4db6b594bdfc5617583d531690844a713ec49ad8` | `3ec62b36844f6edbed99270ff4ee9a1f5631fd4c` | В базе | 8/0/0 | — |
| [#55](https://github.com/dimkk/sobol5/pull/55) | `76beb9877eb104f917b14ec2f95dc2e564f83909` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 3/0/0 | — |
| [#56](https://github.com/dimkk/sobol5/pull/56) | `95ea3d6d95d0da4312bf12ef5b985f2bdb296c67` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 2/0/0 | — |
| [#57](https://github.com/dimkk/sobol5/pull/57) | `3e69ffd9d694d852ae38af8a4e61e9e02c92ec5b` | `e320aa21707264ac3fda63a5fd663fdb27e76a72` | В базе | 4/0/0 | — |
| [#58](https://github.com/dimkk/sobol5/pull/58) | `9de8a2ca9ce31955b0540d63e2fc048cd2737628` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | Проверки в базе | 2/0/0 | — |
| [#59](https://github.com/dimkk/sobol5/pull/59) | `1da93149548367eab38572355bc007505abee679` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 9/0/0 | — |
| [#60](https://github.com/dimkk/sobol5/pull/60) | `0c645aaae596834961624d07886ad08ab3cb0229` | `3e69ffd9d694d852ae38af8a4e61e9e02c92ec5b` | В базе | 5/0/0 | — |
| [#61](https://github.com/dimkk/sobol5/pull/61) | `9a424092998055a69823dffd02560fc8e1f026b1` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 10/0/0 | — |
| [#62](https://github.com/dimkk/sobol5/pull/62) | `22b870fb6d72500b54e6c8938610b25fda96c06e` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 0/0/0 | — |
| [#63](https://github.com/dimkk/sobol5/pull/63) | `659677bb71538243db672fcab009b97a3c200836` | `0c645aaae596834961624d07886ad08ab3cb0229` | В базе | 3/0/0 | — |
| [#64](https://github.com/dimkk/sobol5/pull/64) | `0ac434da58c813135c89386ec40168a4434d6d4f` | `374af2f992834b6cdedff03de46c6c1b6ccb611b` | В базе | 3/5/0 | [46459715715](https://github.com/dimkk/sobol5/actions/runs/46459715715), [46459715759](https://github.com/dimkk/sobol5/actions/runs/46459715759), [46459715592](https://github.com/dimkk/sobol5/actions/runs/46459715592), [46459715594](https://github.com/dimkk/sobol5/actions/runs/46459715594), [46459715667](https://github.com/dimkk/sobol5/actions/runs/46459715667) |
| [#65](https://github.com/dimkk/sobol5/pull/65) | `57fb86561ec0bc004de26007e152accd57359711` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 16/0/0 | — |
| [#66](https://github.com/dimkk/sobol5/pull/66) | `c84a2dabc3b8455a6f551ab42d8db24ea29fe155` | `4db6b594bdfc5617583d531690844a713ec49ad8` | В базе | 6/1/0 | [46461039451](https://github.com/dimkk/sobol5/actions/runs/46461039451) |
| [#67](https://github.com/dimkk/sobol5/pull/67) | `1090e669e0213eed312426560caa69021a3ff348` | `373925972037f070a41a8bddec2b9aae32b61a60` | Проверки в базе | 1/1/0 | [46461061603](https://github.com/dimkk/sobol5/actions/runs/46461061603) |
| [#68](https://github.com/dimkk/sobol5/pull/68) | `6d2ee853530ef1d61156fa928082a25ebef544c5` | `0c645aaae596834961624d07886ad08ab3cb0229` | Проверки в базе | 1/1/0 | [46461648263](https://github.com/dimkk/sobol5/actions/runs/46461648263) |
| [#69](https://github.com/dimkk/sobol5/pull/69) | `117e6d83955253eb4320af08394128f224e1d919` | `57fb86561ec0bc004de26007e152accd57359711` | В базе | 10/2/0 | [46461693334](https://github.com/dimkk/sobol5/actions/runs/46461693334), [46461693202](https://github.com/dimkk/sobol5/actions/runs/46461693202) |
| [#70](https://github.com/dimkk/sobol5/pull/70) | `74ce0582e5357493111be4ca9434112afc418868` | `117e6d83955253eb4320af08394128f224e1d919` | В базе | 3/1/0 | [46462215437](https://github.com/dimkk/sobol5/actions/runs/46462215437) |
| [#71](https://github.com/dimkk/sobol5/pull/71) | `594cf59e8da4b0a9da802fbe18205f9045dd5561` | `6ba5930e4faa704e1c8259db1dfa69f775130fbb` | Проверки в базе | 1/1/0 | [46472401723](https://github.com/dimkk/sobol5/actions/runs/46472401723) |
| [#72](https://github.com/dimkk/sobol5/pull/72) | `30059d0dca564a41bd033dfd755f86bb88fbb396` | `414d9ca590930600011067be73ae3b915e34279e` | Проверки в базе | 3/0/0 | — |
| [#73](https://github.com/dimkk/sobol5/pull/73) | `89f928c06fc0428224c047fd0f16cdfb4a32809b` | `1090e669e0213eed312426560caa69021a3ff348` | Проверки в базе | 2/0/0 | — |
| [#74](https://github.com/dimkk/sobol5/pull/74) | `e49fecdd234d8600b0b76bf7065aef371f00f667` | `c84a2dabc3b8455a6f551ab42d8db24ea29fe155` | В базе | 4/1/0 | [46462554372](https://github.com/dimkk/sobol5/actions/runs/46462554372) |
| [#75](https://github.com/dimkk/sobol5/pull/75) | `4273efa6dc25736feeb7332ea394c93e2b31de5e` | `414d9ca590930600011067be73ae3b915e34279e` | Проверки в базе | 2/0/0 | — |
| [#76](https://github.com/dimkk/sobol5/pull/76) | `401dc470230d17ec8b5758fafc766d526f9647bc` | `74ce0582e5357493111be4ca9434112afc418868` | В базе | 5/1/0 | [46464183823](https://github.com/dimkk/sobol5/actions/runs/46464183823) |
| [#77](https://github.com/dimkk/sobol5/pull/77) | `2ece652fe0f5fb42da53fe64babe4fce8bae1607` | `659677bb71538243db672fcab009b97a3c200836` | В базе | 3/0/0 | — |
| [#78](https://github.com/dimkk/sobol5/pull/78) | `106b099caff129d87b9ec0b500370b87f6cd074f` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 0/0/0 | — |
| [#79](https://github.com/dimkk/sobol5/pull/79) | `5897abe0b849a6ab6597b916f7ca53c52e73a184` | `1da93149548367eab38572355bc007505abee679` | В базе | 5/1/0 | [46464401151](https://github.com/dimkk/sobol5/actions/runs/46464401151) |
| [#80](https://github.com/dimkk/sobol5/pull/80) | `c666e37f58005ca49e156cb20a87f4a12f31f8df` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 0/0/0 | — |
| [#81](https://github.com/dimkk/sobol5/pull/81) | `16c932310113157ac4ec0d089f8c3de363df25d3` | `d789629fb3abd2062d97a67de221e2c35504c1c0` | В базе | 7/1/0 | [46466673994](https://github.com/dimkk/sobol5/actions/runs/46466673994) |
| [#82](https://github.com/dimkk/sobol5/pull/82) | `39c0cb0377e464faeb6e16944da85e15fcdc9640` | `414d9ca590930600011067be73ae3b915e34279e` | Проверки в базе | 2/1/0 | [46472118715](https://github.com/dimkk/sobol5/actions/runs/46472118715) |
| [#83](https://github.com/dimkk/sobol5/pull/83) | `bb1b2b876623acc6b50f998ddbfb7eaf36bdb1ca` | `414d9ca590930600011067be73ae3b915e34279e` | Проверки в базе | 2/0/0 | — |
| [#84](https://github.com/dimkk/sobol5/pull/84) | `5737e9ddd0a807805f3f10b715b422e6693dfc0d` | `117e6d83955253eb4320af08394128f224e1d919` | В базе | 13/1/0 | [46466808196](https://github.com/dimkk/sobol5/actions/runs/46466808196) |
| [#85](https://github.com/dimkk/sobol5/pull/85) | `ac6da9537b2b4d426659fab27295bd42adb5f7eb` | `5737e9ddd0a807805f3f10b715b422e6693dfc0d` | SUPERSEDED | 2/0/0 | — |
| [#86](https://github.com/dimkk/sobol5/pull/86) | `457f0d0d2294cdfba6b70406adcc994b4cd2bb49` | `414d9ca590930600011067be73ae3b915e34279e` | Проверки в базе | 1/1/1 | [46467332926](https://github.com/dimkk/sobol5/actions/runs/46467332926) |
| [#87](https://github.com/dimkk/sobol5/pull/87) | `8c62502c54d5b4e42ae110e2cae5be9262c4cc73` | `5737e9ddd0a807805f3f10b715b422e6693dfc0d` | В базе | 4/0/0 | — |
| [#88](https://github.com/dimkk/sobol5/pull/88) | `c62cdf36b574cb7edd38f6ed501dfe7909c1c64f` | `16c932310113157ac4ec0d089f8c3de363df25d3` | Проверки в базе | 2/1/0 | [46467993658](https://github.com/dimkk/sobol5/actions/runs/46467993658) |
| [#89](https://github.com/dimkk/sobol5/pull/89) | `61b28330c7c44eab8b344351bf34b867b28b3b98` | `16c932310113157ac4ec0d089f8c3de363df25d3` | В базе | 6/0/0 | — |
| [#90](https://github.com/dimkk/sobol5/pull/90) | `62db23da2d4f693f819a1cc91d42d3e0b3286a02` | `5737e9ddd0a807805f3f10b715b422e6693dfc0d` | В базе | 11/2/0 | [46468490228](https://github.com/dimkk/sobol5/actions/runs/46468490228), [46468490319](https://github.com/dimkk/sobol5/actions/runs/46468490319) |
| [#91](https://github.com/dimkk/sobol5/pull/91) | `edb46bf8f3394b5721ebdfae2ac04ce1a206ce4e` | `62db23da2d4f693f819a1cc91d42d3e0b3286a02` | В базе | 5/0/0 | — |
| [#92](https://github.com/dimkk/sobol5/pull/92) | `e7d0cf0d01821feeb3588714983155b5d46e9f24` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 18/1/0 | [46489505544](https://github.com/dimkk/sobol5/actions/runs/46489505544) |
| [#94](https://github.com/dimkk/sobol5/pull/94) | `741fa601e3a347573aeee7d1e16d4c9079b67c0a` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 0/0/0 | — |
| [#95](https://github.com/dimkk/sobol5/pull/95) | `03f0b05fe395b4b253eae30f1c988a05adab4dce` | `62db23da2d4f693f819a1cc91d42d3e0b3286a02` | В базе | 5/3/0 | [46473168560](https://github.com/dimkk/sobol5/actions/runs/46473168560), [46473168457](https://github.com/dimkk/sobol5/actions/runs/46473168457), [46473168383](https://github.com/dimkk/sobol5/actions/runs/46473168383) |
| [#96](https://github.com/dimkk/sobol5/pull/96) | `d9c74470bfb29fe0b88d620c10f39d658d8b0d75` | `61b28330c7c44eab8b344351bf34b867b28b3b98` | В базе | 7/0/0 | — |
| [#97](https://github.com/dimkk/sobol5/pull/97) | `7f4bb125c51ca8d2fbbe8c8b73b3a0204b2b462e` | `ccff049f805c7ddd43eb5f78597a0c95e5c64876` | Проверки в базе | 1/1/0 | [46474542321](https://github.com/dimkk/sobol5/actions/runs/46474542321) |
| [#98](https://github.com/dimkk/sobol5/pull/98) | `738eb11b1e2bcde558e8e340910566203032a4d5` | `62db23da2d4f693f819a1cc91d42d3e0b3286a02` | В базе | 2/0/0 | — |
| [#99](https://github.com/dimkk/sobol5/pull/99) | `1bf626b6605975cad11b27e3afe725cebec6c3c8` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 0/0/0 | — |
| [#100](https://github.com/dimkk/sobol5/pull/100) | `f13f6ae7a3d4fec5f17bd0fabad721c604fa2456` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 19/0/0 | — |
| [#101](https://github.com/dimkk/sobol5/pull/101) | `2116f50a2e0cd0fd66afb133bd2fecd301498c6e` | `62db23da2d4f693f819a1cc91d42d3e0b3286a02` | В базе | 18/1/0 | [46479540697](https://github.com/dimkk/sobol5/actions/runs/46479540697) |
| [#102](https://github.com/dimkk/sobol5/pull/102) | `ee2cf2c2e112d21e503999c0f723a2fa88564d5d` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 18/3/2 | [46474444691](https://github.com/dimkk/sobol5/actions/runs/46474444691), [46474444647](https://github.com/dimkk/sobol5/actions/runs/46474444647), [46474445338](https://github.com/dimkk/sobol5/actions/runs/46474445338) |
| [#103](https://github.com/dimkk/sobol5/pull/103) | `f222ecae5ac35d1757aef41496f9fbb7db0502e6` | `03f0b05fe395b4b253eae30f1c988a05adab4dce` | В базе | 5/1/0 | [46475971763](https://github.com/dimkk/sobol5/actions/runs/46475971763) |
| [#104](https://github.com/dimkk/sobol5/pull/104) | `a2eb9cab6713a6bd4568453ab0d4f2228a3a7de0` | `62db23da2d4f693f819a1cc91d42d3e0b3286a02` | Проверки в базе | 4/0/0 | — |
| [#105](https://github.com/dimkk/sobol5/pull/105) | `49fb8f8538e838cb5ab87c64774d728fb0b7970a` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 19/0/0 | — |
| [#106](https://github.com/dimkk/sobol5/pull/106) | `48a83d3f418f38025b5e9a819723d48b5b031042` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 18/3/2 | [46476724624](https://github.com/dimkk/sobol5/actions/runs/46476724624), [46476724973](https://github.com/dimkk/sobol5/actions/runs/46476724973), [46476724561](https://github.com/dimkk/sobol5/actions/runs/46476724561) |
| [#108](https://github.com/dimkk/sobol5/pull/108) | `a07cbbcce4ce62b477b659aa2f8c07e104c03787` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 0/4/0 | [46478034365](https://github.com/dimkk/sobol5/actions/runs/46478034365), [46478034345](https://github.com/dimkk/sobol5/actions/runs/46478034345), [46478034439](https://github.com/dimkk/sobol5/actions/runs/46478034439), [46478034448](https://github.com/dimkk/sobol5/actions/runs/46478034448) |
| [#110](https://github.com/dimkk/sobol5/pull/110) | `cfc51e8471c00f3a17007cea4c79583e546689c0` | `414d9ca590930600011067be73ae3b915e34279e` | В базе | 17/5/1 | [46478958782](https://github.com/dimkk/sobol5/actions/runs/46478958782), [46478958637](https://github.com/dimkk/sobol5/actions/runs/46478958637), [46478958516](https://github.com/dimkk/sobol5/actions/runs/46478958516), [46478958346](https://github.com/dimkk/sobol5/actions/runs/46478958346), [46478958382](https://github.com/dimkk/sobol5/actions/runs/46478958382) |
| [#111](https://github.com/dimkk/sobol5/pull/111) | `ee277fd64bb15d7c220407bdb605677eac7aa84c` | `2116f50a2e0cd0fd66afb133bd2fecd301498c6e` | В базе | 0/0/0 | — |
| [#112](https://github.com/dimkk/sobol5/pull/112) | `730721c908ef747e19db0eac710fd7a6e581c238` | `2116f50a2e0cd0fd66afb133bd2fecd301498c6e` | В базе | 1/1/0 | [46493300427](https://github.com/dimkk/sobol5/actions/runs/46493300427) |
| [#113](https://github.com/dimkk/sobol5/pull/113) | `3882d3d4782b2f8c46384276d8cace0e7270af0c` | `2116f50a2e0cd0fd66afb133bd2fecd301498c6e` | Проверки в базе | 0/1/0 | [46490668246](https://github.com/dimkk/sobol5/actions/runs/46490668246) |
| [#114](https://github.com/dimkk/sobol5/pull/114) | `16dcdc027d637dc9d6ca6e32e1c1243094de56f3` | `2116f50a2e0cd0fd66afb133bd2fecd301498c6e` | В базе | 7/1/0 | [46492977376](https://github.com/dimkk/sobol5/actions/runs/46492977376) |
| [#115](https://github.com/dimkk/sobol5/pull/115) | `204ba357b094b2cc2c98b5f7fdaa4a130589de35` | `72b55829427bb810130e08169f56439d7e428108` | Проверки в базе | 0/0/0 | — |
| [#116](https://github.com/dimkk/sobol5/pull/116) | `ebca366d388563a448a63761cfead6791ddf8693` | `2116f50a2e0cd0fd66afb133bd2fecd301498c6e` | Проверки в базе | 1/1/0 | [46493730509](https://github.com/dimkk/sobol5/actions/runs/46493730509) |
| [#117](https://github.com/dimkk/sobol5/pull/117) | `01f9b4a172ea2aa237147318f7cdda220c18bc11` | `f598efe130f829bcaf439dffc86b79e3fc964a9e` | В базе | 7/1/0 | [46490882662](https://github.com/dimkk/sobol5/actions/runs/46490882662) |
| [#119](https://github.com/dimkk/sobol5/pull/119) | `262df27b67628690ee068d5b9eb8c58d39e7f93d` | `b62a570ac86262949bac7128aee2b7022bdcf7ef` | В базе | 8/0/0 | — |
| [#121](https://github.com/dimkk/sobol5/pull/121) | `d6a9ff784cfbb49b322ad32e879512c188478cf8` | `31fa28a5b9ff3dd47025365d946bb20ab2b97a20` | NOT_MERGE | 0/1/0 | [46560643610](https://github.com/dimkk/sobol5/actions/runs/46560643610) |
| [#123](https://github.com/dimkk/sobol5/pull/123) | `ad4023c84c8e4385e67827c0f95a86c27b6349fa` | `dcdc5e6c4b0ccb02a91a1bd90f1eab5df9d62eeb` | HOLD → #124, #125 | 18/2/0 | [49076768891](https://github.com/dimkk/sobol5/actions/runs/49076768891), [49076768667](https://github.com/dimkk/sobol5/actions/runs/49076768667) |
