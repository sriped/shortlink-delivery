# Short-link API contract

## Create a link

Send a JSON object with a required `url` string. The destination must be an absolute HTTP or HTTPS URL with a host. A missing or invalid destination returns `400 Bad Request`.

```http
POST /links HTTP/1.1
Content-Type: application/json

{"url":"https://example.org/guide?chapter=2"}
```

```http
HTTP/1.1 201 Created
Content-Type: application/json
Location: /Ab3xK9q2

{"code":"Ab3xK9q2","path":"/Ab3xK9q2"}
```

The service generates the code. The response body and the Location header identify the same short path. Clients should treat the code as opaque.

## Follow a link

```http
GET /Ab3xK9q2 HTTP/1.1
```

```http
HTTP/1.1 302 Found
Location: https://example.org/guide?chapter=2
```

The redirect preserves the destination's path and query string. A successfully created link must still resolve after the service restarts.

## Look up an unknown code

Given that no link has been created with code `unused42`, the lookup returns 404 without a redirect destination.

```http
GET /unused42 HTTP/1.1
```

```http
HTTP/1.1 404 Not Found
```

The [redirect analytics design](redirect-analytics.md) describes the planned statistics endpoint and which requests count.
