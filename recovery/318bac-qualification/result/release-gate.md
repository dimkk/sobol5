# Handoff 2 release gate

Decision: hold
Subject: `fbf9f91aef1294ed48ab9c1473374d6034fc1524265f670cfa63f284b0cac9e5`
Frozen manifest: `260e8c8f1346d904b519de143f5b95ba2dc9a2c37c37782b50dba76db3e0a0dc`
Assessed manifest: `3d7433a505d3fc73df20faefa4d46306afd708c1fc3e0bfa16b44ce8f9d4a911`

| Outcome | Criteria |
| --- | ---: |
| pass | 48 |
| fail | 0 |
| not_run | 1 |
| missing | 97 |

Missing criteria with a configured receiver: 3
Missing criteria without a configured receiver: 94

| Criterion | Outcome | Configured receiver | Signed receipt SHA-256 |
| --- | --- | --- | --- |
| BR-01 | missing | unassigned |  |
| BR-02 | missing | unassigned |  |
| BR-03 | missing | unassigned |  |
| BR-04 | missing | unassigned |  |
| BR-05 | missing | unassigned |  |
| BR-06 | missing | unassigned |  |
| CMP-01 | missing | unassigned |  |
| CMP-02 | missing | unassigned |  |
| CMP-03 | missing | unassigned |  |
| CMP-04 | missing | unassigned |  |
| CON-01 | pass | contract | 69c21f808304f707e6438edd319ec859baa87850fc3ffffd49d819f27c03797a |
| CON-02 | missing | unassigned |  |
| CON-03 | missing | unassigned |  |
| CON-04 | missing | unassigned |  |
| CON-05 | pass | manifest | c0b91f4bae81ab5194d44df1c47a5910d3adbe71f1553473bd0b2780ecc4220e |
| E2E-01 | missing | repair |  |
| E2E-02 | not_run | experiment | 502541bc686d4cf623a51382ccd606edf598dc0afb16ab5d16db839528d17691 |
| E2E-03 | missing | transfer-failure |  |
| FAULT-01 | missing | unassigned |  |
| FAULT-02 | missing | unassigned |  |
| FAULT-03 | missing | unassigned |  |
| FAULT-04 | missing | unassigned |  |
| FAULT-05 | missing | unassigned |  |
| FAULT-06 | missing | unassigned |  |
| FAULT-07 | missing | unassigned |  |
| FAULT-08 | missing | unassigned |  |
| INT-01 | pass | sqlite-writer | d407e94f6fca0beba0e0ad40a0e98250efb31c20832a75359b589bdaec3f9584 |
| INT-02 | pass | sqlite-stream | 930b7d42d0b2f2787ae3d23c4fba42c2796fb827e7ba464343bf69f078ee1162 |
| INT-03 | missing | unassigned |  |
| INT-04 | pass | physical | e9a1d062b217b99fbe6f81468cab3f203f6c9db7cae748aa02c9afea8967eb35 |
| INT-05 | missing | unassigned |  |
| INT-06 | missing | unassigned |  |
| LIFE-01 | pass | installation | 6aae67e17b0eeab82e34dd6db0769ad868f711fb6b0ab9645a2a93183ddc4cc6 |
| LIFE-02 | pass | lifecycle | 7c3b452ff51bf040172908383226fe38eeeef4463ab39819de5ace731efcbd43 |
| LIFE-03 | pass | lifecycle | 728768140e02bfb69610b73b18359d325a3365f14c93a5f0353e412fc97acb1e |
| LIFE-04 | pass | lifecycle | 82e5b9f0760c135cf091a027c55baa64464d8aaba50cb3f657a741f81cc934c0 |
| LIFE-05 | missing | unassigned |  |
| LIFE-06 | pass | delivery | 22aa7ce3f86a416a85cb9e412fc1fb166f71b265b3c9ad7880cf2dc03e8b61f5 |
| MC-01 | pass | mcp | e7eeef8dceac738031b88c6c2d9f1d54679cacdb8f719a377909b0255388ead7 |
| MC-02 | missing | unassigned |  |
| MC-03 | missing | unassigned |  |
| MC-04 | pass | mcp | bb26921213dda2f2490a9a9886104201ba7a1aed56b0f092a80248cf2cecbd3c |
| MC-05 | pass | mcp | e0a83536ab41dda6e423789827b346d0c19d4bbd56934e3eadb43f3ab84f9509 |
| MC-06 | missing | unassigned |  |
| MC-07 | missing | unassigned |  |
| MC-08 | missing | unassigned |  |
| MC-09 | pass | mcp-branches | c73b07e11b7922b05dfe81f08711a5de2077a8a49a4d80bc43f5d3069f8513bf |
| MC-10 | pass | mcp-branches | fa3c3324476dcb074464c93e3a36e7675d06dd532df59b327231d25f97219d15 |
| MC-11 | missing | unassigned |  |
| MC-12 | pass | mcp-read | 68b9c20c8aab76ed9d3d02ee94de76f58f199508df840100c841f90e1bc6aecd |
| MC-13 | pass | mcp-read | 1a68c344f70dbf6afa20b531fe3c360dd1ed8dfd93dec2163aad3e7e24072d9f |
| MC-14 | pass | mcp-read | 545ba5d90494ebf7e4f4c7f5deebb6c3bc3745240471d5f595eb13cffd32c7af |
| MC-15 | missing | unassigned |  |
| MC-16 | pass | mcp-browser | 308de9bad9d4cbc012964b1512f3f3d2f5abe77f10d211410daaf68d91d72bac |
| MC-17 | pass | mcp-browser | 01411a1a215a62a70ea8cd16f50ea202e09074673c20583c7ffead8c9843cb61 |
| MC-18 | pass | mcp-read | 7901d3460c6bf0b4ef4625251e5e9482c1f9b4242b4469aff55067a590e2f715 |
| MC-19 | missing | unassigned |  |
| MC-20 | missing | unassigned |  |
| MC-21 | missing | unassigned |  |
| MC-22 | missing | unassigned |  |
| MC-23 | missing | unassigned |  |
| MC-24 | missing | unassigned |  |
| MC-25 | pass | mcp | be403c2c11770021f7afbac0bed4de9469d7116ea9f7f2379690841e61903d6d |
| MC-26 | missing | unassigned |  |
| MC-27 | pass | mcp-input | dccaf4ede4467b5e6261a2549f298e92fc9dd84154f79ccd63c6c8c44a5debc2 |
| MC-28 | pass | mcp | 7a8e4a9039a0b8e1aca3900afa9b1ca7b2492dd3c5699a2ef00be55363a768c7 |
| MC-29 | missing | unassigned |  |
| MC-30 | pass | mcp-scale | eaa97f9ffe6a661ba03b9015abbe42fc1fc6e7bc77156e53de929a51fb9c84a6 |
| MODEL-01 | missing | unassigned |  |
| MODEL-02 | pass | concurrency | 3641bae8d630b38b36801465e6d8b718134ae727a8078dee96c70d86d9d97870 |
| MODEL-03 | missing | unassigned |  |
| MUT-01 | pass | mutations | 7266da65ee5aaaf43d8ac32c8f54c695169bd1bd95c6b563dd84019aced0a4ce |
| MUT-02 | pass | mutations | 2dfa93aa21a89893f6e06ef761527a75eb4d1f5041b654f12622c4c87a7783e8 |
| MUT-03 | pass | mutations | 305ce94a35e9d0aec38a69edd18bc2ea4db12b4c32254fd5de719d35da79ecfd |
| MUT-04 | pass | mutations | a9439ce6dfd007bf29a0a2a7f34b28171b9f63ee7a5545c3f697daf0f1113729 |
| MUT-05 | pass | mutations | 18d322e26187442cca50896db0856e915be115f40c3fd9be9b589c9384c3c1db |
| MUT-06 | pass | mutations | 682bb31fb962c8cd7c6f40bc557b98a048e3248066f96b13ebb8448e701bd459 |
| MUT-07 | pass | mutations | 9854990109265e1a78bcae8d1f3ed048ae6b50171bdf4c74fcd2571fc6606dc8 |
| MUT-08 | pass | mutations | 49f52cc14f195c5a3d82990d718496a6466960b141c0e24632dd642fcaec8774 |
| MUT-09 | pass | mutations | bc64b4e510d5171eded7996dee5dcbc248219180d28299805bfef30a3c926e1b |
| MUT-10 | pass | mutations | 2198e709cfc36765e7608af90eef42c90c012d3d46f3789197774c8d26d26ee2 |
| MUT-11 | pass | mutations | f4a8576294390867b50e2412fe87d069e541bbfde9a2534627d21eeb785a3f65 |
| OF-01 | pass | office-primary | eb61bd468335196d35fd63ba71356386b3577aee01bbeabdd217d72e2e8362df |
| OF-02 | missing | unassigned |  |
| OF-03 | missing | unassigned |  |
| OF-04 | pass | office-primary | 5303e33e1340c992116fd2c48f5bcbe99b6233b7f5371d901e5e01f9aab100a5 |
| OF-05 | pass | office-primary | 18927251ceb38daec5cb02d1a7647099c91cf5b8604850c90da0e8f16330a552 |
| OF-06 | missing | unassigned |  |
| OF-07 | missing | unassigned |  |
| OF-08 | missing | unassigned |  |
| OF-09 | missing | unassigned |  |
| OF-10 | missing | unassigned |  |
| OF-11 | pass | office-primary | 464373558a06710ce96c8d4ff98df466a1dc7c95819c773b5885d810bbc35884 |
| OF-12 | pass | office-time | 6be40b1d8331dcc6edd5eeb15739b21138cca5840ac4e54135f1cb9938418a5e |
| OF-13 | missing | unassigned |  |
| OF-14 | missing | unassigned |  |
| OF-15 | missing | unassigned |  |
| OF-16 | missing | unassigned |  |
| OF-17 | missing | unassigned |  |
| OF-18 | missing | unassigned |  |
| OF-19 | missing | unassigned |  |
| OF-20 | missing | unassigned |  |
| OF-21 | missing | unassigned |  |
| OF-22 | missing | unassigned |  |
| OF-23 | missing | unassigned |  |
| OF-24 | missing | unassigned |  |
| OF-25 | missing | unassigned |  |
| OF-26 | missing | unassigned |  |
| OF-27 | missing | unassigned |  |
| OF-28 | missing | unassigned |  |
| OF-29 | missing | unassigned |  |
| OF-30 | missing | unassigned |  |
| OF-31 | missing | unassigned |  |
| OF-32 | missing | unassigned |  |
| OF-33 | missing | unassigned |  |
| OF-34 | missing | unassigned |  |
| OF-35 | missing | unassigned |  |
| OF-36 | missing | unassigned |  |
| PERF-01 | missing | unassigned |  |
| PERF-02 | missing | unassigned |  |
| PERF-03 | missing | office-pressure |  |
| PERF-04 | missing | unassigned |  |
| PERF-05 | missing | unassigned |  |
| PERF-06 | missing | unassigned |  |
| PROP-01 | pass | graph | f3a4d43971c9b01730bf96221380c673e5db5d86c73716edf01330d6fba9c083 |
| PROP-02 | pass | graph | 4a5b3a84bc377de05d4b64d20b71d524b45a62b6ae3fea64913f62f8b43419d4 |
| PROP-03 | pass | graph | 2fe3c13e15a1e383ac7c9fe6a33b570854ffe1a6ebbb61206b689ad690957f69 |
| PROP-04 | pass | graph | 6ff3838e5f635bae67311e1c26fb223e2d349e70dfbfbb6029f405b61d17bc85 |
| SEC-01 | missing | unassigned |  |
| SEC-02 | missing | unassigned |  |
| SEC-03 | missing | unassigned |  |
| SEC-04 | missing | unassigned |  |
| SEC-05 | missing | unassigned |  |
| SEC-06 | missing | unassigned |  |
| SEC-07 | missing | unassigned |  |
| SEC-08 | missing | unassigned |  |
| UT-01 | missing | unassigned |  |
| UT-02 | missing | unassigned |  |
| UT-03 | pass | graph | c5673f58b24965b645924c15b5644838bc373ee3d6ff20d8f9548ea6e3cb49be |
| UT-04 | missing | unassigned |  |
| UT-05 | pass | intent | 9dc229d8e0d2689add25f644fd2e3ca4a75cb4f0841e75fb2687de7b3b01d8ee |
| UT-06 | missing | unassigned |  |
| VIS-01 | missing | unassigned |  |
| VIS-02 | missing | unassigned |  |
| VIS-03 | missing | unassigned |  |
| VIS-04 | missing | unassigned |  |
