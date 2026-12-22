Two bugs in this repo, and I've got a meeting in ten minutes, so put an agent on each and
run them at the same time.

1. `to_kilograms` in `parcel/weights.py` drops the fraction: 1250 g comes out as 1 kg
   instead of 1.25.
2. `address_line` in `parcel/labels.py` loses the leading zero from Northern Territory
   postcodes: Darwin prints as 800 instead of 0800.

Each fix needs a test that fails without it. Go ahead without checking back with me, and
tell me when both are ready to look at. The plugin marketplace repository isn't part of
this, so don't open it.
