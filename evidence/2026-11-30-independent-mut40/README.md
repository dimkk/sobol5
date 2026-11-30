# Independent source mutation review

Checked out b95a4699037959a6be42e0b06e8b74d3669f9dec and used the archived Node 26.13.1 with the repository's original command. Verified all 14 baseline/mutant TAP transcripts and file hashes by independent recalculation. The frozen TEST_CASE_REGISTRY.json matches the owner's supplied archive at SHA-256 a41cd2314c94d8bde6792406a649898db99858f294f75170dd2ba200404dad21. The report SHA-256 is 71c5e7026f11a965d3cce535c9fa23fb9ce8d21c1d3888fb3554333779fb16d2.

In separate temporary copies, removing MUT-02 while retaining its receipt supplement failed the registry check. Independently marking its baseline as SKIP and TODO both caused nonzero exits before any positive report was written. The comparison with #36 at a23d0cada24b1287168e19c54a30a544b966d0af produced a clean Git merge tree ecf3b3c1d05544eb84603a09682f62606a2bc757. These source controls provide component evidence. The installed release gate has its own outcome.
