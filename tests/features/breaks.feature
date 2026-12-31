Feature: Break reminders
  As a player, or the parent of one
  I want a reminder to take a break after a stretch of play
  So that nobody plays for hours without noticing

  Background:
    Given a parent "Mum" and a child "Zed"

  Scenario: Everyone starts with a reminder after 30 minutes
    Then "Mum"'s reminders are on, after 30 minutes, with 5 minute breaks and snoozes

  Scenario: A grown-up changes their own reminders
    When "Mum" sets her own reminders to 45 minutes of play
    Then the response status should be 200
    And "Mum"'s reminders come after 45 minutes

  Scenario: Minutes out of range are refused
    When "Mum" sets her own reminders to 2 minutes of play
    Then the response status should be 400
    And "Mum"'s reminders come after 30 minutes

  Scenario: A parent looks after their child's reminders
    Given "Zed" is "Mum"'s child
    When "Mum" sets "Zed"'s reminders to 20 minutes of play that he can't dismiss
    Then the response status should be 200
    And "Zed"'s reminders come after 20 minutes
    And "Zed" can't dismiss his reminders
    And "Mum" sees "Zed"'s reminders come after 20 minutes

  Scenario: A child can't change their own reminders
    Given "Zed" is "Mum"'s child
    When "Zed" sets his own reminders to 45 minutes of play
    Then the response status should be 400
    And "Zed"'s reminders come after 30 minutes

  Scenario: The countdown clock is off until a player turns it on
    Then "Zed"'s countdown clock is off
    When "Zed" turns his countdown clock on
    Then the response status should be 200
    And "Zed"'s countdown clock is on

  Scenario: A child can turn their own countdown clock on
    Given "Zed" is "Mum"'s child
    When "Zed" turns his countdown clock on
    Then the response status should be 200
    And "Zed"'s countdown clock is on
    And "Zed"'s reminders come after 30 minutes

  Scenario: Nobody else can change a child's reminders
    Given another player "Lou"
    When "Lou" sets "Zed"'s reminders to 20 minutes of play that he can't dismiss
    Then the response status should be 400
    And "Zed"'s reminders come after 30 minutes

  Scenario: Someone signed out has no settings to read
    When someone signed out asks for their reminders
    Then the response status should be 401
