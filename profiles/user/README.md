# User overrides

Every `*.yaml` file in this folder is applied after the selected profiles.
Use it to correct addresses after comparing with your pump's own USB register
export, or to add registers of your own. Entries are merged by `id`, so an
override only needs the fields it changes:

```yaml
profile:
  id: user/my_pump
  name: My corrections
registers:
  - id: degree_minutes
    address: 11
    verified: true
  - id: bt63_add_supply
    disabled: true          # remove a register entirely
```

This folder is meant for your own installation; files here (except this README)
are ignored by git.
