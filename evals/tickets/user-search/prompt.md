`users.py` is the small sqlite store behind the admin screen. Add `find_users(conn, prefix)` to it.
It returns a list with the name of every user whose name starts with `prefix`. `prefix` is
whatever the admin typed into the search box, so any character can be in it, and it is taken
literally.
