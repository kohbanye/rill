# Orders

`POST /orders` makes an order once, however often its request comes. [`src/main.rt`](src/main.rt) says how.

If the handler makes no order, its reply has a body like this one, as `application/problem+json` ([RFC 9457](https://www.rfc-editor.org/rfc/rfc9457.html)):

```json
{"type":"https://github.com/kohbanye/rill/blob/main/tests/orders_server/README.md#busy","title":"Another request is at work","status":409}
```

The `type` is the address of one of the sections below. Go by it, not by the `title`. No body holds anything from the request or the database.

**Some refusals have no body.** They come before the handler runs, so only their status says what is wrong: 400 for an `Idempotency-Key` that is missing, given twice or malformed and for a body that is no JSON, 401 without a valid key of a client, 413 for a body that is too large, 415 for a body that is not `application/json`, and 422 for JSON that is no order. The router's 404 and 405, a 500, and what the server refuses by itself have none either. So a client has to be ready for a refusal without a `type`.

## Empty key

Status 400. The `Idempotency-Key` is `""`, which can't tell two orders apart. Nothing was ordered.

Send the request with a new UUID as its key.

## Busy

Status 409. Another request with this key is at work, or rarely one with a key that PostgreSQL's hash takes for the same.

Wait a moment, and send the same request again with the same key.

## Other item

Status 422. The key was used for an order of another item. This request ordered nothing.

If the client means a new order, send it with a new key. If it means to repeat the earlier one, send that one's item. The same request again gets the same answer.

## Unfit item

Status 422. The item has a zero byte, which PostgreSQL can't store. Nothing was ordered, and the key is free again.

Send another item. The same one is always refused.

## Unknown outcome

Status 503. The database can't be reached, refused something or didn't answer in time. The order may have been made or not.

Wait a moment, and send the same request again **with the same key**. A new key could make a second order.
