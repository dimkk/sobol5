import { useEffect, useState } from "react";
import { Button } from "../components/ui/button";
import { checked, type Call, type Entity, type Scope } from "./model";

// Scoped summaries intentionally omit all parents. Only an installation owner can ask
// the server to resolve the path in the full organization, at exactly the selected cut.
export function ScopeParents({
  call,
  scope,
  seq,
  onSelect,
}: {
  call: Call;
  scope: Scope;
  seq: number;
  onSelect: (id: string) => void;
}) {
  const [parents, show] = useState<Entity[]>([]);
  useEffect(() => {
    let current = true;
    async function read() {
      const root = scope.rootId;
      if (!root) return;
      const seen = new Set<string>();
      const chain: Entity[] = [];
      let id: string | null = root;
      while (current && id && !seen.has(id)) {
        seen.add(id);
        const point = checked(
          await call("entity.get", {
            scope: { ...scope, rootId: null, extent: "subtree" },
            readPoint: { mode: "at", branchId: scope.branchId, commitSeq: seq },
            args: { entityId: id },
          }),
        );
        const node: Entity = point.data.entity;
        if (
          point.readPoint.commitSeq !== seq ||
          point.readPoint.branchId !== scope.branchId ||
          node.id !== id
        )
          return;
        if (id !== root && node.parentId) chain.push(node);
        id = node.parentId;
      }
      if (current && !id) show(chain.reverse());
    }
    void read().catch(() => {
      if (current) show([]);
    });
    return () => {
      current = false;
    };
  }, [call, scope, seq]);
  return (
    <>
      {parents.map((node) => (
        <span key={node.id}>
          {" "}
          /{" "}
          <Button size="sm" variant="link" onClick={() => onSelect(node.id)}>
            {node.title}
          </Button>
        </span>
      ))}
    </>
  );
}
