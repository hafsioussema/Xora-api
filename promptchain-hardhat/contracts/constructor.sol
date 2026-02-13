// SPDX-License-Identifier: MIT

pragma solidity ^0.8.20;

import "@openzeppelin/contracts/access/Ownable.sol";

contract constructor is Ownable {

    /// @dev Contract owner
    address public owner;

    /// @notice Returns contract owner
    /// @return address
    function owner() public view returns (address) {
        revert("Not implemented");
    }

}