# Orders

`POST /orders` makes an order once, however often its request comes. [`src/main.rt`](src/main.rt) says how.

The reply to an order that was made is a 200 with the order as JSON. A request of the same client that comes again with the same `Idempotency-Key` and item gets that same order, and none is made. Each client has keys of its own: with another client's `Authorization`, the same request is about that client's orders, and makes one unless that client used the key before.

If the handler refuses, its reply has a body like this one, as `application/problem+json` ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html)):

```json
{"type":"https://github.com/kohbanye/rill/blob/main/tests/orders_server/README.md#busy","title":"Another request is at work","status":409}
```

The `type` is the address of one of the sections below. Go by it, not by the `title`. No such body holds anything from the request or the database.

**Some refusals have no body.** They come before the handler runs, so only their status says what is wrong: 400 for an `Idempotency-Key` that is missing, given twice or malformed and for a body that is no JSON, 401 unless there is one `Authorization`, with `Bearer` in any case, one space or more and the key of a client, 413 for a body that is too large, 415 without exactly one `Content-Type` that is `application/json` or with any `Content-Encoding`, even `identity`, and 422 for JSON that is no order. The router's 404 and 405 and what the server refuses by itself have none either. So a client has to be ready for a refusal without a `type`.

**A 504 and a 500 are different.** They have no body either, but the order may have been made. A 504 says that the time of the request was up, 5 seconds after its first question to the database, and it can come while the database keeps the order. A 500 can come at any time. After both, do what [Unknown outcome](#unknown-outcome) says: send the same request again with the same `Idempotency-Key`, and you get the order if it was made, or it is made now, but never twice. While the database is still at work on the first request, you get [Busy](#busy).

Only an order that was made is kept with its key. A refusal, a 500 or a 504 isn't, so the same request can succeed later. Some services differ: [Stripe](https://docs.stripe.com/api/idempotent_requests), for example, keeps the first reply in its API v1 and gives it again, also if that is a 500.

## Empty key

Status 400. The `Idempotency-Key` is `""`, which can't tell two orders apart. Nothing was ordered.

Send the request with a new UUID as its key.

## Busy

Status 409. Another request with this key is at work, or rarely one with a key that PostgreSQL's hash takes for the same.

Wait a moment, and send the same request again with the same key.

## Other item

Status 422. The key was used for an order of another item. This request ordered nothing.

If the client means a new order, send it with a new key. If it means to repeat the earlier one, send that one's item. The key stays with the earlier item, so the same request again is refused again, as here or as [Busy](#busy).

## Unfit item

Status 422. The item has a zero byte, which PostgreSQL can't store. Nothing was ordered, and the key isn't used up.

Send another item, with the same key or a new one. With the same key it can be [Busy](#busy) for a moment. The same item is never taken.

## No order

Status 503. The database can't be reached, no connection to it came free in time, or it refused something before the order was to be kept. This request ordered nothing.

Wait a moment, and send the same request again with the same `Idempotency-Key`. An earlier one with that key may have made the order, and then the client gets that.

## Unknown outcome

Status 503. The database was asked to keep the order, and didn't say whether it did. The order may have been made or not.

Wait a moment, and send the same request again **with the same `Idempotency-Key` and as the same client**. A new key, or another client, could make a second order.
