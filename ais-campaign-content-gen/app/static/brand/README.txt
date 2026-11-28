AIS brand assets

Source of the logo
- ais-logo.png was provided by the user (AIS approved asset), 524x191 RGBA with a transparent background.
- Deloitte's list (row 1) pointed at https://logos-world.net/wp-content/uploads/2023/03/AIS-Logo.png. That URL
  returns a Cloudflare "verify you are human" page to scripts, so it was not used.

Files
- ais-logo.png      the approved asset, unmodified. composer.js draws it on every creative.
- ais-logo-ui.png   176x64 uniform downscale of ais-logo.png for the app header (show it 32 px tall).
- brand.json        logo file names, aspect ratio, clear-space ratio and the allowed logo anchors.
- placements.json   channel sizes served by GET /api/placements (data/placements.json overrides it).

Logo rules the composer applies
- The logo scales uniformly; its aspect ratio (524:191) is never changed, never recoloured, never cropped.
- Clear space on every side is 0.25 x the logo height. The composer draws a white plate with that padding
  behind the mark, so the black wordmark reads on dark scenes without a recolour. Swap in an official reversed
  logo if AIS supplies one.
- The position is one of the anchors in brand.json. The logo is never AI-generated: scene prompts forbid logos.
