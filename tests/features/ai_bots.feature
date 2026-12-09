Feature: AI bots
  As a player
  I want to make bots that an AI plays for me, through an MCP server
  So that I can seat them at my tables and play alongside them

  Background:
    Given a player "Kyle" with an AI bot "Claude Bot"

  Scenario: An AI plays as the bot with a personal access token
    Given "Kyle" makes a token for the bot with scopes "games:read,games:play"
    And "Kyle" hosts a table and seats the bot
    When the AI connects to the MCP server with the token
    Then the MCP server says it offers the game's tools
    And the AI sees the table among its bot's games

  Scenario: The MCP server needs a token
    When the AI connects to the MCP server without a token
    Then the response status should be 401

  Scenario: A revoked token stops working
    Given "Kyle" makes a token for the bot with scopes "games:read,games:play"
    When "Kyle" revokes the token
    And the AI connects to the MCP server with the token
    Then the response status should be 401

  Scenario: A read-only token can look but not move
    Given "Kyle" makes a token for the bot with scopes "games:read"
    And "Kyle" hosts a table and seats the bot
    When the AI tries to make a move with the token
    Then the tool answers with an error mentioning "games:play"

  Scenario: Nobody else can seat your bot
    Given another player "Mallory"
    When "Mallory" hosts a table and tries to seat the bot
    Then the response status should be 404

  Scenario: You sit at the table before you seat your bot
    Given another player "Mallory"
    When "Mallory" hosts a table
    And "Kyle" tries to seat the bot at "Mallory"'s table
    Then the response status should be 403

  Scenario: Nobody else sees your bots or makes tokens for them
    Given another player "Mallory"
    Then "Mallory" has no AI bots
    When "Mallory" tries to make a token for "Kyle"'s bot
    Then the response status should be 404

  Scenario: The token is shown once
    Given "Kyle" makes a token for the bot with scopes "games:read"
    Then "Kyle"'s list of bots shows the token without its secret
