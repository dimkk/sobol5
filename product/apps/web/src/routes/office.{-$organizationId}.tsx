import { createFileRoute, redirect } from "@tanstack/react-router";
import { lazy, Suspense } from "react";
import { officeSearch } from "../office/model";

const OfficePage = lazy(() => import("../office/OfficePage"));
export const Route = createFileRoute("/office/{-$organizationId}")({
  beforeLoad: ({ context }) => {
    if (context.authGateState.status !== "authenticated")
      throw redirect({ to: "/pair", replace: true });
  },
  validateSearch: officeSearch,
  component: OfficeRoute,
});
function OfficeRoute() {
  const params = Route.useParams(),
    location = Route.useSearch(),
    navigate = Route.useNavigate();
  return (
    <Suspense fallback={<p role="status">Открывается Office…</p>}>
      <OfficePage
        organization={params.organizationId}
        location={location}
        open={(organizationId, search) =>
          void navigate({ to: "/office/{-$organizationId}", params: { organizationId }, search })
        }
      />
    </Suspense>
  );
}
