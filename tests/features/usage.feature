Feature: Usage
  As an admin
  I want to see who plays which games, when and for how long
  So that I know what players enjoy

  Background:
    Given an admin "Kyle" and a player "Zed"

  Scenario: An unlocked admin sees who played what
    When "Zed" plays "boxer" for 120 seconds, ending 0 seconds ago
    Then the response status should be 202
    And "Kyle" sees "Zed" played "boxer" in 1 sitting for 120 seconds

  Scenario: Reports close together are one sitting
    When "Zed" plays "boxer" for 120 seconds, ending 300 seconds ago
    And "Zed" plays "boxer" for 60 seconds, ending 0 seconds ago
    Then "Kyle" sees "Zed" played "boxer" in 1 sitting for 180 seconds

  Scenario: Coming back later is another sitting
    When "Zed" plays "boxer" for 120 seconds, ending 1200 seconds ago
    And "Zed" plays "boxer" for 60 seconds, ending 0 seconds ago
    Then "Kyle" sees "Zed" played "boxer" in 2 sittings for 180 seconds

  Scenario: Two tabs at once don't count twice
    When "Zed" plays "boxer" for 120 seconds, ending 0 seconds ago
    And "Zed" plays "boxer" for 120 seconds, ending 0 seconds ago
    Then "Kyle" sees "Zed" played "boxer" in 1 sitting for about 120 seconds

  Scenario: Each game has its own sittings
    When "Zed" plays "boxer" for 120 seconds, ending 0 seconds ago
    And "Zed" plays "cars" for 60 seconds, ending 0 seconds ago
    Then "Kyle" sees "Zed" played "boxer" in 1 sitting for 120 seconds
    And "Kyle" sees "Zed" played "cars" in 1 sitting for 60 seconds

  Scenario: Players can't see usage
    When "Zed" asks to see usage
    Then the response status should be 403

  Scenario: An admin's login alone can't see usage
    When "Kyle" asks to see usage without unlocking the browser
    Then the response status should be 403

  Scenario: Another game's page can't read it with an unlocked browser
    When another game's page asks to see usage as "Kyle"
    Then the response status should be 403

  Scenario: Someone signed out can't see usage or be recorded
    When someone signed out asks to see usage
    Then the response status should be 401
    When someone signed out plays "boxer"
    Then the response status should be 401

  Scenario: Anyone can see which games are played most, but not by whom
    When "Zed" plays "hot-test-a" for 3000 seconds, ending 0 seconds ago
    And "Zed" plays "hot-test-b" for 3500 seconds, ending 0 seconds ago
    And someone signed out asks which games are popular
    Then the response status should be 200
    And "hot-test-b" is more popular than "hot-test-a" this week and month
    And the answer is only the names of games

  Scenario: A game played often can be more popular than one played for longer
    When "Zed" plays "hot-test-c" for 60 seconds, ending 0 seconds ago
    And "Zed" plays "hot-test-c" for 60 seconds, ending 1200 seconds ago
    And "Zed" plays "hot-test-c" for 60 seconds, ending 2400 seconds ago
    And "Zed" plays "hot-test-d" for 190 seconds, ending 0 seconds ago
    And someone signed out asks which games are popular
    Then "hot-test-c" is more popular than "hot-test-d" this week and month

  Scenario: Nonsense isn't recorded
    When "Zed" plays "NOT A GAME" for 60 seconds, ending 0 seconds ago
    Then the response status should be 400

  Scenario: Deleting an account deletes what it played
    When "Zed" plays "boxer" for 120 seconds, ending 0 seconds ago
    And "Zed"'s account is deleted
    Then nothing "Zed" played is kept
