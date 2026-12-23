# From recipe to hub

> **Proposal.** The check for appended data (`recipes check-append`) exists. The
> staging area, its keys and the publish step do not yet.

## In short

Nobody writes to the hub directly. Data goes to a staging area, is checked
there, and one account copies it to the hub.

```
recipe  -->  staging area  -->  check  -->  publish  -->  hub
             may change          automatic    one account     never changes
```

## Who runs the conversion

| | Who runs it | Access to our storage |
|---|---|---|
| **Normal case** | the Waterpark team | contributor: none |
| **Only you can reach the source files** | you | a key for one staging folder, valid for a limited time |

There is one staging area, whatever storage the data ends up on. So there is
only one place to give access to, and contributors do not need to know where a
store ends up.

## The staging folder

```
staging/<issue number>/<public path of the store>
```

1. **Open:** the contributor can write, overwrite and delete.
2. **Submitted:** the key is withdrawn. From here on nothing changes, so what we
   check is what we publish.
3. **Published** or **sent back:** after publishing the folder is deleted. If
   something is wrong, it opens again.

Folders that nobody touches are deleted after a set time, with a warning in the
issue first.

## Publishing a new store

The path must not exist in the hub yet. If it does, the data needs the next
`wp`. The root `zarr.json` is copied last, so nobody can open a half-copied
store.

## Publishing new time steps

The contributor stages only

- the new chunks
- the last time chunk of each array, if it was not full
- the new metadata (every `zarr.json`)

Then

```bash
recipes check-append <published store> <staged store>
```

compares it with the published store. It refuses if

- a published value, attribute, chunk size or type would change
- a variable or group is added or missing
- a gap in the published data would be filled
- new time steps do not follow the old end
- the levels do not have the same time steps
- the last time chunk is missing, or the metadata is not consolidated

If everything is fine, `--json` lists the objects to copy, in this order: new
chunks, last time chunks, metadata with the root last. **Published objects are
not on that list**, except the last time chunk, whose old values were compared.
So publishing only what is on the list can only append.

Readers see the old length until the metadata is replaced at the end.

This needs only the staged objects and the few published ones they overlap with.
It does not read the whole store again.

It works for gridded stores and for stations. Data from moving platforms has no
shared time axis, so it is refused for now.

The list holds object names, not their contents. That is why the folder is
closed before the check.

## Large datasets

A new store takes its space twice until staging is cleared. If staging and hub
are on the same S3 system, the copy happens inside it and does not go through
our network. If they are not, every byte is read and written once more.

For very large stores that the team converts, there is a shortcut: write to the
final path and leave it out of the catalogue until it is checked. The path is
new, so nothing published can be damaged. Appending always goes through staging.

## Staging and tape

Data that comes back from tape also needs disk space for a while, so it is
tempting to use one area for both. We suggest **two separate areas**, because
the rules are opposite:

| | Conversion staging | Tape recall |
|---|---|---|
| data | unfinished, may change | published, must not change |
| written by | contributors | the tape system |
| deleted when | published or abandoned | not read for a while |
| if it is full | new conversions wait | users cannot get their data |

With one area, a large conversion could block all recalls.

What both can share is the **publish step**. It is the moment a store becomes
unchangeable, and the only place that knows every object. If it writes down a
list of objects with size and checksum, the tape system can use the list to see
that nothing changed since.

## Open questions

1. How large is the staging area, and how long may a folder stay?
2. Is it on the same S3 system as the hub?
3. Who may publish? We suggest a service account and approval by a second person.
4. Do we keep a list of objects with checksums for each store, and where?
