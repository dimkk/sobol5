import type { Event, ReadPoint, Request, Response, Scope } from "./generated/types.ts";
export function matchPoint(point: ReadPoint, scope: Scope): void;
export function checkRequest(request: Request): void;
export function checkResponse(response: Response): void;
export function checkEventPage(events: ReadonlyArray<Event>, branchId: string, watermark: number, readSeq: number): void;
