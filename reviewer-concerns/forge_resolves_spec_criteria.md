## `Expected an alphanumeric snake_case unit id` at studio/forge.py:87 stops portable Forge after the shared reader successfully resolves a legacy ID. A direct check confirmed that `Legacy-Unit` resolves in `impl_loop.py` and is refused by portable Forge. Confidence is high.

load_bearing

Define and test which legacy IDs are safe throughout the portable host before widening its ID guard.