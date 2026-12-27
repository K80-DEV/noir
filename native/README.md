# The Rust part (optional)

When search by meaning is on, NOIR compares a question with every stored message.
This little library does that. Without it NOIR does the same in Python and finds
the same messages, it only takes longer. Measured with 10,000 messages and 4096
numbers per message, reading them from the database included: Python before 0.8.7.5
1.7 s, Python now 0.6 s, with the library less than 0.1 s. With a few thousand messages
you will not notice a difference.

Build it on the machine that runs NOIR. It needs Rust (`rustc`) and nothing else:

```
rustc --test -O native/noir_native.rs -o /tmp/noir-native-test && /tmp/noir-native-test
rustc -O -C panic=abort -C strip=symbols --crate-type cdylib native/noir_native.rs -o noir_native.so
```

Move it next to the file that runs, for example `mv noir_native.so /opt/cairn/`. It
belongs to the owner of that file, and nobody else may write to it, because NOIR
runs what is in it. Then restart NOIR. The log says `Search by meaning uses
noir_native.so`, or why it does not.

To replace it later, use `mv` again. Never copy over it (`cp`) while NOIR runs: that
changes the library under a running program and ends NOIR. To stop using it, delete the
file and restart.

Updates do not touch it. It has a number of its own, and NOIR ignores a library
with another number.
