# File Management

## Drive Space

File Management › Drive Space shows each tracked drive's space split into movies, TV, other files and free space. Choose the drives to track with **Choose Drives**; drives that hold a root folder are suggested.

A network drive reports the space of the whole volume behind it, so other shares on that volume count as Other.

## Duplicates

Duplicates finds extra copies of library titles: more than one video file for a movie or episode, and folders in your root folders named for something already in the library. Extras, samples and Plex's optimized versions aren't counted.

Run a scan (a minute or two on a NAS), then choose which copy to keep for each title. The rest go to the Recycle Bin.

## Orphaned Files

Orphaned Files finds what's in your media folders that nothing in the library points to: other copies, samples, release notes, archives, partial downloads, folders that aren't any title's, and files lying loose in a root folder. A title's own files are left out, and so is what goes with them: subtitles and .nfo files named after a video, the artwork and info files players keep (poster.jpg, fanart.jpg, tvshow.nfo), Plex's extras and optimized versions, and a video a disk scan would still import.

Choose the root folders and run a scan; the result stays until the next one. Pick what to delete (each row says what it is and how much space it frees; a hardlinked file frees nothing while its other copy stays) and it goes to the Recycle Bin.

## Recycle Bin

Files Mastarr deletes for you (from Duplicates, Downgrade on the Movies and TV pages, Library Import, a title's page, or deleting a title with its files) wait in the Recycle Bin on their own drive, so restoring is instant and nothing is copied across the network. **Restore** puts a file back where it was; **Empty** deletes everything in the bin for good.

Choose how long files are kept at the top of the page. After that they're deleted for good by the cleanup in Settings › Schedules. Off means deletions are for good straight away.
