# 10. Adding and removing

**Status: accepted.** The owner asked not to be sent back to Sonarr and Radarr for this.

**Decision.** A user can add a movie or series to Radarr or Sonarr, and remove one. Each takes a
click, for one item. Nothing does it automatically.

- **Off by default**, and turned on per application with Allow Adding and Removing.
- **A client of its own.** `ManageTransport` lets out two requests: a short add with exactly the
  fields we know, and a removal that says `deleteFiles=false`. Anything else is refused, so no
  mistake elsewhere can delete a file or edit something that is there.
- **Files stay.** Harvestarr has no way to delete them, not even as an option.
- **Rechecked immediately before.** To add: that the item exists, isn't in the library, and that the
  quality profile and folder do exist. To remove: that it is the same item and not in the queue.
  If any of that can't be read, nothing is sent.
- **Refused** while the item is downloading, because the download would be left behind.
- **Never retried, always recorded**, as in ADR 5.
- **Lists.** Removing can put the item on the application's own exclusion list, so that an import
  list doesn't bring it back. Adding something by hand works even if it is on there.
- **Searching for a new item** at once also needs Allow Searches.

Sonarr fetches the episodes of a new series after it has answered, so Harvestarr scans at once and
again half a minute later.

**Next.** Import lists themselves: seeing them, turning them on or off, and unblocking an item.
