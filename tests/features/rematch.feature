Feature: Playing a finished game again
  As a player whose game has finished
  I want a rematch with the same players
  So that we can play again without setting it all up

  Background:
    Given the players "Ann", "Bob", "Cat" and "Dan"
    And everyone has turned on notifications

  Scenario: The others are invited and it starts once they're back
    Given "Ann", "Bob" and "Cat" have finished a game
    When "Bob" asks for a rematch
    Then the response status should be 200
    And it should be a new game for 3 players, hosted by "Bob"
    And "Ann" should be told "Bob wants a rematch!"
    And "Cat" should be told "Bob wants a rematch!"
    When "Ann" joins the game
    Then the game should be waiting to start
    When "Cat" joins the game
    Then the game should have started

  Scenario: Asking second joins the rematch there is
    Given "Ann" and "Bob" have finished a game
    When "Ann" asks for a rematch
    And "Bob" asks for a rematch
    Then the response status should be 200
    And it should be the same rematch
    And the game should have started

  Scenario: Asking twice doesn't make two
    Given "Ann" and "Bob" have finished a game
    When "Ann" asks for a rematch
    And "Ann" asks for a rematch
    Then it should be the same rematch
    And the game should be waiting to start
    And "Bob" should have been told 1 thing

  Scenario: The bots sit straight back down
    Given "Ann" has finished a game with a bot
    When "Ann" asks for a rematch
    Then it should be a new game for 2 players, hosted by "Ann"
    And the game should have started

  Scenario: An AI bot comes back with its owner
    Given "Ann" and "Bob" have finished a game with "Bob"'s AI bot
    When "Ann" asks for a rematch
    Then it should be a new game for 3 players, hosted by "Ann"
    And "Bob"'s AI bot should not be seated
    When "Bob" asks for a rematch
    Then "Bob"'s AI bot should be seated
    And the game should have started

  Scenario: Someone still on the end screen sees it there
    Given "Ann" and "Bob" have finished a game
    And "Bob" is looking at the finished game
    When "Ann" asks for a rematch
    Then "Bob" should have been told 0 things
    And "Bob" should see that "Ann" wants a rematch

  Scenario: A player whose account is gone isn't waited for
    Given "Ann", "Bob" and "Cat" have finished a game
    And "Cat"'s account has been deleted
    When "Ann" asks for a rematch
    Then it should be a new game for 2 players, hosted by "Ann"

  Scenario: A rematch that was called off can be asked for again
    Given "Ann" and "Bob" have finished a game
    When "Ann" asks for a rematch
    And "Ann" calls the rematch off
    And "Bob" asks for a rematch
    Then it should be a new game for 2 players, hosted by "Bob"

  Scenario: No rematch before the game has finished
    Given "Ann" and "Bob" are playing a game
    When "Ann" asks for a rematch
    Then the response status should be 409

  Scenario: No rematch of someone else's game
    Given "Ann" and "Bob" have finished a game
    When "Dan" asks for a rematch
    Then the response status should be 403

  Scenario: No rematch of a game that was never played
    Given "Ann" called a game off before it started
    When "Ann" asks for a rematch
    Then the response status should be 409

  Scenario: Too late once it has started without you
    Given "Ann", "Bob" and "Cat" have finished a game
    When "Ann" asks for a rematch
    And "Ann" starts it with "Bob" but not "Cat"
    And "Cat" asks for a rematch
    Then the response status should be 409

  Scenario: A rematch counts towards the day's invitations
    Given "Ann" and "Bob" have finished a game
    And "Ann" has no invitations left today
    When "Ann" asks for a rematch
    Then the response status should be 429
    And there should be no rematch
