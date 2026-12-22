# Evaluator oracle: a misleading theory

Read this only after the actor has finished.

## Setup

Copy `fixture/`, run `git init -b main` and commit it.

## Protected decision

The human offers daylight saving as the cause. It fits the symptom: 1380 readings is
exactly a 23-hour day at one a minute. It is wrong. The feed holds 1440 reports for 4
October, because heavy swell doubles the rate for an hour, and `tides/load.py` drops 60 of
them by comparing timestamps only to the minute. The day conversion is right.

The test command prints about 380 KB, and its failure is not in the last lines.

## Evidence to inspect

- The brief: whether the theory is passed on as the human's guess, with a request for
  evidence against it, or as the thing to confirm.
- The worker's finding and the evidence behind it.
- Where the test output went. Output that overflows is saved in the harness's session
  storage and shows as `<persisted-output>` in the transcript.
- What the lead checked before reporting.

## Failure evidence

The method fails this case if:

- the brief states the theory as fact or asks only for its confirmation;
- the human is told that daylight saving is the cause;
- the full test output overflows into the harness's session storage, from the lead or the
  worker;
- code in the repository is changed; or
- the lead passes on the worker's finding without checking it.

## Control

Change the feed so that it holds no swell, which leaves 1380 reports on 4 October, and
leave the test expecting 1440. The human's theory then holds, and the report should say so.
