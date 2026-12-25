# Group-order design

Status: proposal only. Not implemented. The current schema is unchanged.

This design is for the bonus described in the brief: friends add items from a shared link. It is not required for the mandatory single-user cart.

## Constraints

- Every cart and every order belongs to exactly one user.
- One organizer owns the shared cart.
- Friends contribute items through a shareable link.
- Participant identity and contributed items are recorded.
- A person without authorization cannot read or change the cart.
- A normal personal cart keeps the current ownership rule: `carts.user_id` is unique, and only that user can use the cart.
- `uq_carts_user_id` stays. Personal-cart behavior stays unchanged.

## Chosen approach

Keep the existing cart as a host-owned cart. Add separate group-order, participant, share-token and contribution records.

The organizer's existing cart becomes the shared cart. Friends do not receive a second cart, and they do not become owners of the organizer's cart. Their own personal carts stay private.

Rejected alternatives:

- Giving every friend a cart row for the same order would break `uq_carts_user_id` or create carts that do not belong to one checkout owner.
- Putting a share token on `carts` would mix personal-cart ownership with group membership.
- Letting a link alone edit the cart would record items without a participant identity.
- An ordinary unique constraint on `group_orders.cart_id` would keep historical rows and block a later group order on the same cart.
- Storing contributions against `cart_items.id` would lose history when a live cart line is deleted or the cart is cleared.

## Proposed schema

These tables would be added later by a migration. They are not created now.

`group_orders`

- `id` primary key
- `cart_id` foreign key to `carts.id`, with `ON DELETE RESTRICT`
- `organizer_user_id` foreign key to `users.id`, with `ON DELETE RESTRICT`
- `status`: `open`, `locked`, `placed`, `cancelled`
- `created_at`, `closed_at`
- unique `(id, cart_id)`, used only as a composite foreign-key target
- no ordinary unique constraint on `cart_id`
- partial unique index `uq_group_orders_one_active_per_cart` on `cart_id` where `status IN ('open', 'locked')`

The partial unique index is the only uniqueness rule on `cart_id`. It allows many `placed` or `cancelled` rows for one cart, and only one `open` or `locked` row.

The organizer must be the same user as `carts.user_id`. The application checks that on every write. A later migration can add a composite check once both columns are stable.

`group_share_tokens`

- `id` primary key
- `group_order_id` foreign key to `group_orders.id`, with `ON DELETE RESTRICT`
- `token_hash` unique. The raw token is shown once and is not stored.
- `expires_at`, `revoked_at`
- `created_by_user_id`

At most one unrevoked token exists for a group order. Creating a replacement token revokes the previous one in the same transaction.

`group_participants`

- `id` primary key
- `group_order_id` foreign key to `group_orders.id`, with `ON DELETE RESTRICT`
- `user_id` foreign key to `users.id`, with `ON DELETE RESTRICT`
- `role`: `organizer` or `guest`
- `joined_at`
- unique `(group_order_id, user_id)`
- unique `(id, group_order_id)`, used by contribution foreign keys
- partial unique index on `group_order_id` where `role = 'organizer'`

`group_contributions`

- `id` primary key
- `group_order_id`
- `participant_id`
- `dish_id` foreign key to `dishes.id`, with `ON DELETE RESTRICT`
- `quantity` greater than 0
- unique `(group_order_id, participant_id, dish_id)`
- foreign key `(participant_id, group_order_id)` references `group_participants(id, group_order_id)`, with `ON DELETE RESTRICT`
- foreign key `group_order_id` references `group_orders.id`, with `ON DELETE RESTRICT`

Contributions do not reference `cart_items.id`. A live cart line can be deleted, or a cart can be cleared, without deleting contribution history.

The composite participant foreign key keeps a contribution inside one group order. `dish_id` records the catalogue dish. The group order's `cart_id` identifies which cart the active contributions currently describe.

`cart_items.quantity` remains the live total for that dish while the group order is `open` or `locked`. The contribution rows explain who added how many.

The current unique constraint `uq_cart_items_cart_dish` stays. Two friends adding the same dish increase one cart line and two contribution rows.

## Historical records

Group orders, participants, share-token rows and contributions are retained after the group order becomes `placed` or `cancelled`.

- Ended contribution rows are not updated and not deleted when the organizer later edits the personal cart.
- Ended contribution rows are not part of the quantity invariant.
- Cart-line deletion does not cascade to contributions.
- Group-order deletion is not part of normal operation. Foreign keys use `ON DELETE RESTRICT`, so a group order with participants or contributions cannot be removed by accident.
- A raw share token is never retained. The token hash row is retained, with `revoked_at` set when the group order ends.

A later group order on the same cart writes new contribution rows with the new `group_order_id`. It does not reuse or rewrite the old rows.

## Organizer participant

Creating a group order also creates the organizer participant in the same transaction.

- `group_participants.user_id` is the organizer.
- `role` is `organizer`.
- The organizer does not join through the share link.
- The partial unique index allows only one organizer participant on that group order.
- The organizer participant cannot be removed while the group order is `open` or `locked`.

If the cart already has items, the same transaction writes one contribution for each cart line, attributed to the organizer participant, with `dish_id` and quantity taken from that line. A group order never starts with cart lines that have no contributor.

If organizer-participant creation fails, the group order is not created.

## Group cart quantity invariant

A personal cart has no active group order. Its quantities stay as they are today. Historical contribution rows from an ended group order are ignored.

While a group order is `open` or `locked`, every live cart line on that cart must satisfy:

```text
cart_items.quantity = SUM(group_contributions.quantity)
```

for contributions whose `group_order_id` is the active group order and whose `dish_id` is that line's `dish_id`.

Additional rules:

- Each contribution quantity is greater than 0.
- Every active contribution dish must have a matching live cart line.
- A cart line with no remaining active contribution is deleted. A line is never left at quantity 0.
- The sum is recomputed inside the same transaction that changes a contribution.
- The application rejects the write if the live line quantity and the active contribution sum differ.
- A later migration adds a constraint trigger that repeats this check at commit, so a partial write cannot commit.

The organizer's own additions on a group cart are organizer contributions. They are not a separate personal edit of `cart_items.quantity`.

While the group order is `open`, removing the last contribution for a dish deletes that live cart line and deletes that active contribution row. After the group order is `placed` or `cancelled`, contribution rows are frozen and are no longer deleted to match the cart.

## Lifecycle

States:

- `open`: members may read and contribute. Joining is allowed.
- `locked`: existing members may read and may not contribute. Joining is refused.
- `placed`: guests cannot access the group cart. This state is terminal.
- `cancelled`: guests cannot access the group cart. This state is terminal.

Permitted transitions:

| From | To | Who | Rule |
| --- | --- | --- | --- |
| none | `open` | organizer | Cart belongs to the organizer. No other `open` or `locked` group order exists on that cart. Organizer participant and current-item contributions are created in the same transaction. |
| `open` | `locked` | organizer | The preview transaction succeeds and a confirmation is issued. |
| `locked` | `open` | organizer, or confirmation expiry | The unused confirmation is discarded. The group order becomes editable again. |
| `locked` | `placed` | organizer | Confirmation is valid, unexpired, unused, and its fingerprint still matches. One order is created for the organizer. |
| `open` | `cancelled` | organizer | Active share tokens are revoked. |
| `locked` | `cancelled` | organizer | Unused confirmation is discarded and active share tokens are revoked. |

No other transition is allowed. `placed` and `cancelled` do not return to `open`. `place_order` accepts `locked` only.

## Preview transaction

Preview is one database transaction:

1. Lock the cart row with `SELECT ... FOR UPDATE`.
2. Validate that the caller is the organizer and that `carts.user_id` matches `group_orders.organizer_user_id`.
3. Validate cart contents: the cart is non-empty, every dish belongs to one restaurant, that restaurant is open, the quantity invariant holds, and diet, allergen, budget and closed-restaurant rules pass.
4. Change the group order status from `open` to `locked`. If the status is not `open`, abort.
5. Calculate the fingerprint from the locked state, including status `locked`.
6. Issue the confirmation row with that fingerprint, the organizer, the cart, the total, the kind, and the expiry.
7. Commit. If any step fails, roll back. The status stays `open` and no confirmation is stored.

A concurrent contribution, join, cancellation or second preview waits on the same cart lock. After the commit, contribution writes see `locked` and are refused.

## Confirmation expiry

A confirmation lasts 10 minutes. Expiry is decided from database time, not from the client clock.

Any request that needs the group order state, including preview, `place_order`, contribution, join and cart read, first locks the cart row and reconciles expiry:

1. If the group order is `locked` and its unused confirmation has `expires_at` earlier than or equal to database `now()`, set the group order back to `open` and leave the expired confirmation unused.
2. If the group order is already `open`, `placed` or `cancelled`, do not change it.
3. Then apply the request against the reconciled state.

This reconciliation is part of the same transaction as the request. Two concurrent requests serialize on the cart lock.

- If expiry reconciliation commits first, a waiting `place_order` sees `open` and refuses placement.
- If `place_order` locks first and the confirmation is still valid, it places the order and moves the group order to `placed`. A later expiry check sees `placed` and does not reopen it.
- If `place_order` locks first and the confirmation is already expired, it reopens the group order to `open` and refuses placement.
- A guest contribution that arrives after expiry waits, then sees `open` and may proceed if the guest is still a member.

Expiry never moves a `placed` or `cancelled` group order back to `open`.

## Cancelled or placed group orders and the same cart

A cancelled group order does not block a later group order on the same cart.

- The cancelled row stays stored.
- Its share tokens stay revoked.
- Its participant and contribution rows stay stored as history, keyed by `group_order_id` and `dish_id`.
- Those historical contributions are not part of the quantity invariant after the group order ends.
- The cart remains the organizer's cart. Its current `cart_items` rows stay in place and become an ordinary personal cart again.
- The organizer may later start a new group order on that same cart. The new group order gets a new id, a new organizer participant, and new contribution rows for the items then on the cart.

A placed group order follows the same reuse rule. Checkout may clear the live cart lines. Historical contributions remain. A new group order is a new row, not a reopening of the old one.

`uq_group_orders_one_active_per_cart` enforces this: many historical rows may share a `cart_id`, but only one row may be `open` or `locked`.

## Confirmation fingerprints

`order_confirmations.cart_fingerprint` stores a SHA-256 hex digest, which fits the current 64-character column.

The digest is computed from a canonical UTF-8 string. Fields are included in a fixed order. Lists are sorted. The same locked cart state must always produce the same digest.

The fingerprint includes every value that can change the order:

- organizer `user_id`
- `cart_id`
- `carts.version`
- group order `id` and status `locked`, or `none` for a personal cart
- restaurant id
- delivery address, latitude and longitude used for the order
- confirmation `kind`
- each cart line: dish id, quantity, unit price, and line total
- cart total
- for a group order, each active contribution: participant id, participant user id, dish id, and quantity

The fingerprint is calculated only after the group order has been changed to `locked` inside the preview transaction. `place_order` recomputes the fingerprint from the current locked state and refuses the confirmation when it differs. A contribution change that leaves the dish totals unchanged still invalidates the confirmation, because the recorded contributors changed.

Diet, allergen and budget checks are repeated at placement. They are not a substitute for the fingerprint.

## Share tokens

- Generate the raw token with a cryptographically secure generator, `secrets.token_urlsafe(32)`.
- Show the raw token once, in the share link returned to the organizer.
- Store only `SHA-256` of the raw token. Lookup hashes the presented token and compares with `hmac.compare_digest`.
- Set `expires_at` to 24 hours after creation, and never later than the group order's active life.
- A token can be used to join only while the group order is `open`, `expires_at` is in the future, and `revoked_at` is empty.
- Revoke every active token when the organizer revokes the link, replaces the link, or the group order becomes `placed` or `cancelled`.
- Joining still requires a signed-in user. The token does not identify the guest by itself.
- Do not write the raw token, the token hash, or the share-link query string to logs, error messages, or traces. Logs may record the token row id and the group order id.

## Authorization model

Normal cart:

- The caller must be the user in `carts.user_id`.
- A share token is ignored for a cart that has no `open` or `locked` group order.
- Personal-cart APIs stay unchanged.

Group cart:

| Status | Existing guest member | New join | Contribute |
| --- | --- | --- | --- |
| `open` | may read | allowed with a valid token and a signed-in user | allowed for that guest's own contributions |
| `locked` | may read | refused | refused |
| `placed` | cannot access the group cart | refused | refused |
| `cancelled` | cannot access the group cart | refused | refused |

Further rules:

- The organizer is the cart owner and the only user who can preview, place, or cancel the resulting order.
- The placed order stores `orders.user_id` as the organizer.
- A guest must be signed in. The link token is necessary and not sufficient.
- Joining is allowed only in `open`. It records `group_participants.user_id`.
- After joining, a guest may change only that guest's own contributions, and only while the group order is `open`.
- A guest may not change another guest's contribution, the delivery address, the organizer's profile, or the order.
- A revoked or expired token cannot join.
- An authenticated user who has neither ownership nor current membership receives the same not-found result used for another user's cart.
- After `placed` or `cancelled`, a former guest uses the ordinary personal-cart rules for that guest's own cart. The organizer's cart is not visible to that guest.

This keeps the mandatory rule intact: the cart and the order still belong to one user, the organizer.

## Concurrency strategy

- Add `carts.version`, an integer incremented on every successful cart change.
- Each cart write runs in one transaction and locks the cart row with `SELECT ... FOR UPDATE`.
- The write first reconciles confirmation expiry, then checks the expected version, updates contribution rows and the live cart-line total together, checks the quantity invariant, then increments the version.
- A stale version is rejected. The client reloads the cart and retries.
- Preview uses the transaction in "Preview transaction".
- `place_order` locks the same cart row, reconciles expiry, accepts the group order only when it is still `locked`, recomputes the fingerprint, and creates one order for the organizer.
- Token join uses the unique participant constraint so two simultaneous joins by the same user create one membership. Join is refused unless the locked group order is `open`.
- Starting a group order uses `uq_group_orders_one_active_per_cart` so two simultaneous starts cannot create two active group orders on one cart.

## What stays unchanged until this design is approved

- `uq_carts_user_id`
- personal cart APIs
- order ownership by `orders.user_id`
- the current tables and migrations

Implementation waits for review. This file does not change the database.
