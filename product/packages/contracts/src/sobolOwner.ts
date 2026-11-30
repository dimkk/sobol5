import * as Schema from "effect/Schema";

// The desktop renderer chooses organization operations and scope, never a URL or authentication headers.
const name = Schema.String.check(
  Schema.isPattern(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,39}$/),
);
const revision = Schema.Int.check(Schema.isGreaterThanOrEqualTo(0));
const scoped = {
  branch: name,
  root: Schema.optionalKey(name),
  scope: Schema.Literals(["self", "subtree"]),
};
const request = Schema.String.check(
  Schema.isPattern(/^[A-Za-z0-9][A-Za-z0-9._:-]{0,159}$/),
);
export const SobolOwnerCommand = Schema.Union([
  Schema.Struct({
    op: Schema.Literal("catalog"),
    branch: Schema.optionalKey(name),
  }),
  Schema.Struct({
    op: Schema.Literals(["view", "replay"]),
    ...scoped,
    at: Schema.optionalKey(revision),
  }),
  Schema.Struct({
    op: Schema.Literals(["pause", "resume", "checkpoint"]),
    ...scoped,
    expected: revision,
    request,
  }),
  Schema.Struct({
    op: Schema.Literal("fork"),
    branch: name,
    checkpoint: Schema.String.check(Schema.isPattern(/^[a-f0-9]{64}$/)),
    request,
  }),
  Schema.Struct({
    op: Schema.Literal("compare"),
    branch: name,
    other: name,
    at: Schema.optionalKey(revision),
    otherAt: Schema.optionalKey(revision),
  }),
]);
export type SobolOwnerCommand = typeof SobolOwnerCommand.Type;
