Feature: Inviting friends to a game
  As a host
  I want to choose how many play and invite my friends
  So that they hear about it, and the game starts once we're all here

  Background:
    Given the players "Ann", "Bob", "Cat" and "Dan"
    And everyone has turned on notifications

  Scenario: A friend is invited and told
    Given "Ann" makes a game for 2 players
    When "Ann" invites "Bob"
    Then the response status should be 201
    And "Bob" should be told "Ann has invited you to a game!"
    And "Bob" should have an invitation from "Ann"

  Scenario: The game starts by itself when the last friend joins
    Given "Ann" makes a game for 3 players
    And "Ann" has invited "Bob"
    And "Ann" has invited "Cat"
    When "Bob" joins the game
    Then the game should be waiting to start
    And "Ann" should be told "Bob joined your game: 2 of 3 seated."
    When "Cat" joins the game
    Then the game should have started
    And "Ann" should be told "Your game has started!"
    And "Bob" should be told "Ann's game has started!"
    And "Cat" should not be told the game has started
    And "Cat" should have no invitations

  Scenario: A bot in the last seat starts the game too
    Given "Ann" makes a game for 2 players
    When "Ann" adds a bot
    Then the game should have started

  Scenario: A game without a number of players waits for its host
    Given "Ann" makes a game
    When "Bob" joins the game
    And "Cat" joins the game
    And "Dan" joins the game
    Then the game should be waiting to start

  Scenario: Players are told when the host starts early
    Given "Ann" makes a game for 4 players
    And "Bob" has joined the game
    When "Ann" starts the game
    Then "Bob" should be told "Ann's game has started!"

  Scenario: Someone looking at the game isn't told what they can see
    Given "Ann" makes a game for 2 players
    And "Ann" is looking at the game
    When "Bob" joins the game
    Then the game should have started
    And "Ann" should not be told the game has started

  Scenario: An invited friend's seat is kept for them
    Given "Ann" makes a game for 2 players
    And "Ann" has invited "Bob"
    When "Cat" joins the game
    Then the response status should be 409
    And the game should be waiting to start
    When "Bob" joins the game
    Then the game should have started

  Scenario: Saying no frees the seat and tells the host
    Given "Ann" makes a game for 2 players
    And "Ann" has invited "Bob"
    When "Bob" says no to the invitation
    Then the response status should be 200
    And "Ann" should be told "Bob can't make your game."
    And "Bob" should have no invitations
    When "Ann" invites "Bob"
    Then the response status should be 409
    When "Cat" joins the game
    Then the game should have started

  Scenario: Nobody is told twice about one game
    Given "Ann" makes a game for 2 players
    And "Ann" has invited "Bob"
    When "Ann" takes back "Bob"'s invitation
    Then "Bob" should have no invitations
    When "Ann" invites "Bob"
    Then the response status should be 201
    And "Bob" should have been told 1 thing

  Scenario: A friend without notifications gets an email, one a day
    Given "Bob" has no notifications
    And "Ann" makes a game for 2 players
    When "Ann" invites "Bob"
    Then the friend should have been told by "email"
    And "Bob" should have been emailed 1 time
    Given "Cat" makes a game for 2 players
    When "Cat" invites "Bob"
    Then the friend should have been told by "none"
    And "Bob" should have been emailed 1 time

  Scenario: Only as many friends as there are seats
    Given "Ann" makes a game for 2 players
    And "Ann" has invited "Bob"
    When "Ann" invites "Cat"
    Then the response status should be 409

  Scenario: Only the host can invite
    Given "Ann" makes a game for 4 players
    And "Bob" has joined the game
    When "Bob" invites "Cat"
    Then the response status should be 403
    And "Cat" should have no invitations

  Scenario: Inviting someone who doesn't exist
    Given "Ann" makes a game for 2 players
    When "Ann" invites nobody we know
    Then the response status should be 404

  Scenario: Only the host or the friend can end an invitation
    Given "Ann" makes a game for 2 players
    And "Ann" has invited "Bob"
    When "Cat" takes back "Bob"'s invitation
    Then the response status should be 403
    And "Bob" should have an invitation from "Ann"

  Scenario: The host changes how many play
    Given "Ann" makes a game for 4 players
    When "Ann" changes it to 2 players
    Then the response status should be 200
    When "Bob" joins the game
    Then the game should have started

  Scenario: The number can't leave out someone seated or invited
    Given "Ann" makes a game for 4 players
    And "Bob" has joined the game
    And "Ann" has invited "Cat"
    When "Ann" changes it to 2 players
    Then the response status should be 409

  Scenario: Only the host chooses how many play
    Given "Ann" makes a game for 4 players
    When "Bob" changes it to 2 players
    Then the response status should be 403

  Scenario: A game can't be for five
    When "Ann" tries to make a game for 5 players
    Then the response status should be 400

  Scenario: Friends are the people you've played with
    Given "Ann" makes a game for 4 players
    And "Bob" has joined the game
    Then "Ann"'s friends should be "Bob"
    And "Cat" should have no friends

  Scenario: Strangers can't see who is invited
    Given "Ann" makes a game for 4 players
    And "Ann" has invited "Bob"
    Then "Cat" should see 1 kept seat but not whose

  Scenario: Deleting an account frees the seat kept for it
    Given "Ann" makes a game for 2 players
    And "Ann" has invited "Bob"
    When "Bob"'s account is deleted
    And "Cat" joins the game
    Then the game should have started
