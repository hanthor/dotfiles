# reilly.asia branding for Spindle's sign-in pages

The palette and Inter font of https://reilly.asia, for the `[branding]`
table added in [tuna-os/spindle#1258](https://github.com/tuna-os/spindle/pull/1258).

Not deployed yet. Apply only once the VPS runs a release that has that
change: an older Spindle refuses to start on the unknown table.

1. Copy this directory to `/srv/spindle/brand/`.
2. Mount it in `compose.yaml`: `./brand:/etc/spindle/brand:ro` on `spindle`.
3. Add to `spindle.toml`:

   ```toml
   [branding]
   logo_file = "/etc/spindle/brand/avatar.webp"
   stylesheet_file = "/etc/spindle/brand/reilly.css"
   ```
