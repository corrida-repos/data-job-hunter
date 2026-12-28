# Company logos

The PNG filenames use the employer IDs in `config/employers.json`. The catalog in `sources.json` records the originating page, image URL, source type, and checksum for each asset. The collection includes official wordmarks, brand marks, and branded website icons. Some website icons were retrieved through public favicon indexes.

The workflow links to each image at the Git revision that published the alert. ntfy displays it as an image attachment in the web feed and can use it as an icon on supported clients. The iPhone system banner can retain the ntfy icon.

When adding an employer, store its PNG under the same employer ID and record its source in the catalog. Keep historical assets for older alerts. Logos remain the property of their respective owners.

The `previews` directory holds test-only layouts made from the corresponding original assets. The compact test places a small logo on a shallow transparent canvas because the web client sizes attachments to the full card width.
