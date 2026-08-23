// SPDX-License-Identifier: MIT
pragma solidity ^0.8.25;

import "@openzeppelin/contracts/token/ERC20/IERC20.sol";
import "@openzeppelin/contracts/utils/cryptography/ECDSA.sol";
import "@openzeppelin/contracts/utils/cryptography/MessageHashUtils.sol";

/// @title USDCVault
/// @notice Verrouille des USDC et les libère sur présentation d'un message signé par un oracle
contract USDCVault {
    using ECDSA for bytes32;

    IERC20 public immutable usdc;
    address public immutable oracle;

    struct Lock {
        address depositor;
        uint256 amount;
        bool released;
    }

    mapping(bytes32 => Lock) public locks;

    event Locked(bytes32 indexed lockId, address indexed depositor, uint256 amount);
    event Released(bytes32 indexed lockId, address indexed recipient, uint256 amount);

    error AlreadyReleased();
    error InvalidSignature();
    error LockNotFound();
    error ZeroAmount();

    constructor(address _usdc, address _oracle) {
        usdc = IERC20(_usdc);
        oracle = _oracle;
    }

    /// @notice Verrouille un montant d'USDC et retourne un lockId unique
    /// @param amount Montant d'USDC à verrouiller (en unités token)
    function lock(uint256 amount) external returns (bytes32 lockId) {
        if (amount == 0) revert ZeroAmount();

        lockId = keccak256(abi.encodePacked(msg.sender, amount, block.timestamp, block.prevrandao));

        locks[lockId] = Lock({depositor: msg.sender, amount: amount, released: false});

        usdc.transferFrom(msg.sender, address(this), amount);

        emit Locked(lockId, msg.sender, amount);
    }

    /// @notice Libère les USDC verrouillés sur présentation d'une signature oracle valide
    /// @param lockId Identifiant du verrou
    /// @param recipient Adresse qui recevra les USDC
    /// @param signature Signature ECDSA de l'oracle sur (lockId, recipient)
    function release(bytes32 lockId, address recipient, bytes calldata signature) external {
        Lock storage l = locks[lockId];

        if (l.amount == 0) revert LockNotFound();
        if (l.released) revert AlreadyReleased();

        bytes32 messageHash = keccak256(abi.encodePacked(lockId, recipient));
        bytes32 ethSignedHash = MessageHashUtils.toEthSignedMessageHash(messageHash);

        if (ethSignedHash.recover(signature) != oracle) revert InvalidSignature();

        l.released = true;

        usdc.transfer(recipient, l.amount);

        emit Released(lockId, recipient, l.amount);
    }
}
