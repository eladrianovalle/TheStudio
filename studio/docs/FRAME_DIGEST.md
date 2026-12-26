# The parent digest of a drawn board

A decision on a frame with parts does not name an attempt or a hand-in. It names a digest of what its
parts were approved on, so the decision stops counting as soon as that evidence changes. This page is
the format, for any tool that wants to compute the same value as `motora frames` (`digest` in
`studio/frame_state.py`).

## Format

Take the frame's counted children: its unit leaves, and its drawn children that are not dropped. The
digest exists only when every one of them is approved.

1. Write one line per counted child: its address, a tab, the basis its standing approval names, a
   newline (`\n`).
   - A unit leaf's address is `unit.<unit_id>` and its basis is the attempt id of the approved delivery.
   - A drawn child with a hand-in has its frame id as address and the hand-in's event id as basis.
   - A drawn child with parts of its own has its frame id as address and its own digest as basis.
2. Sort the lines by the bytes of the address.
3. Join them, encode as UTF-8, and take SHA-256 in lower-case hex.

Approver names and the ids of decision events are not in a line, so a second approval of the same
evidence leaves the digest as it was. A child sent back and approved again on the same evidence gives
the same digest again. The digest of no lines is the SHA-256 of the empty string; no frame is decided
on it, because a frame with no counted child reads by its own marks or its hand-in.

## Test vector, three levels

Frame `F` holds the unit `wall` and the frame `G`. `G` holds the unit `dust` and the frame `H`. `H`
has no parts and was handed in. The approved evidence is attempt
`00000000-0000-4000-8000-000000000001` for `wall`, attempt `00000000-0000-4000-8000-000000000002` for
`dust`, and the hand-in event `00000000-0000-4000-8000-000000000003` on `H`.

```json
{
  "lines": {
    "G": "H\t00000000-0000-4000-8000-000000000003\nunit.dust\t00000000-0000-4000-8000-000000000002\n",
    "F": "G\t904471f8a529146f1a9d83fc4f783119c475cd0d73cf9492b5e78c3859e67ae6\nunit.wall\t00000000-0000-4000-8000-000000000001\n"
  },
  "digests": {
    "G": "904471f8a529146f1a9d83fc4f783119c475cd0d73cf9492b5e78c3859e67ae6",
    "F": "41bf2f70a0d9c80fbe0ebfbb39e0d82f2285e1972ad9e861b6904d52a61a9d7d"
  }
}
```

`studio/tests/test_frame_state.py` builds this board and checks that the reader gives these two
digests.
