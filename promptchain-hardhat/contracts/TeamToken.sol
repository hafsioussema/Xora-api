// SPDX-License-Identifier: MIT

pragma solidity ^0.8.20;

/**
 * @title TeamToken
 * @dev ERC20 Token with linear vesting schedule for team members
 */
contract TeamToken {
    string public name = "TeamToken";
    string public symbol = "TEAM";
    uint8 public decimals = 18;
    uint256 public totalSupply;
    address public owner;

    mapping(address => uint256) public balanceOf;
    mapping(address => mapping(address => uint256)) public allowance;

    // ── Vesting ──
    struct VestingSchedule {
        uint256 totalAmount;
        uint256 startTime;
        uint256 cliffDuration;
        uint256 vestingDuration;
        uint256 released;
        bool revoked;
    }

    mapping(address => VestingSchedule) public vestingSchedules;
    address[] public vestingBeneficiaries;
    uint256 public totalVested;

    event Transfer(address indexed from, address indexed to, uint256 value);
    event Approval(address indexed owner, address indexed spender, uint256 value);
    event VestingCreated(address indexed beneficiary, uint256 amount, uint256 startTime, uint256 cliffDuration, uint256 vestingDuration);
    event TokensReleased(address indexed beneficiary, uint256 amount);
    event VestingRevoked(address indexed beneficiary, uint256 unvestedAmount);

    modifier onlyOwner() {
        require(msg.sender == owner, "Not owner");
        _;
    }

    constructor() {
        owner = msg.sender;
        totalSupply = 200000000 * 10 ** decimals;
        balanceOf[msg.sender] = totalSupply;
    }

    // ── ERC20 Functions ──

    function transfer(address to, uint256 amount) public returns (bool) {
        require(balanceOf[msg.sender] >= amount, "Insufficient balance");
        balanceOf[msg.sender] -= amount;
        balanceOf[to] += amount;
        emit Transfer(msg.sender, to, amount);
        return true;
    }

    function approve(address spender, uint256 amount) public returns (bool) {
        allowance[msg.sender][spender] = amount;
        emit Approval(msg.sender, spender, amount);
        return true;
    }

    function transferFrom(address from, address to, uint256 amount) public returns (bool) {
        require(balanceOf[from] >= amount, "Insufficient balance");
        require(allowance[from][msg.sender] >= amount, "Allowance exceeded");
        allowance[from][msg.sender] -= amount;
        balanceOf[from] -= amount;
        balanceOf[to] += amount;
        emit Transfer(from, to, amount);
        return true;
    }

    function mint(address to, uint256 amount) public onlyOwner returns (bool) {
        totalSupply += amount;
        balanceOf[to] += amount;
        emit Transfer(address(0), to, amount);
        return true;
    }

    function burn(uint256 amount) public returns (bool) {
        require(balanceOf[msg.sender] >= amount, "Insufficient balance");
        balanceOf[msg.sender] -= amount;
        totalSupply -= amount;
        emit Transfer(msg.sender, address(0), amount);
        return true;
    }

    // ── Vesting Functions ──

    /**
     * @dev Creates a vesting schedule for a team member
     * @param beneficiary Address of the team member
     * @param amount Total tokens to vest
     * @param cliffDuration Cliff period in seconds (e.g., 180 days = 15552000)
     * @param vestingDuration Total vesting duration in seconds (e.g., 730 days = 63072000)
     */
    function createVestingSchedule(
        address beneficiary,
        uint256 amount,
        uint256 cliffDuration,
        uint256 vestingDuration
    ) external onlyOwner {
        require(beneficiary != address(0), "Invalid beneficiary");
        require(amount > 0, "Amount must be > 0");
        require(vestingDuration > cliffDuration, "Vesting must exceed cliff");
        require(vestingSchedules[beneficiary].totalAmount == 0, "Schedule exists");
        require(balanceOf[msg.sender] >= amount, "Insufficient balance");

        // Lock tokens from owner
        balanceOf[msg.sender] -= amount;
        totalVested += amount;

        vestingSchedules[beneficiary] = VestingSchedule({
            totalAmount: amount,
            startTime: block.timestamp,
            cliffDuration: cliffDuration,
            vestingDuration: vestingDuration,
            released: 0,
            revoked: false
        });

        vestingBeneficiaries.push(beneficiary);
        emit VestingCreated(beneficiary, amount, block.timestamp, cliffDuration, vestingDuration);
    }

    /**
     * @dev Calculate vested amount for a beneficiary
     */
    function vestedAmount(address beneficiary) public view returns (uint256) {
        VestingSchedule memory schedule = vestingSchedules[beneficiary];
        if (schedule.totalAmount == 0 || schedule.revoked) return 0;
        if (block.timestamp < schedule.startTime + schedule.cliffDuration) return 0;
        if (block.timestamp >= schedule.startTime + schedule.vestingDuration) {
            return schedule.totalAmount;
        }
        return (schedule.totalAmount * (block.timestamp - schedule.startTime)) / schedule.vestingDuration;
    }

    /**
     * @dev Release vested tokens to the caller
     */
    function releaseVestedTokens() external {
        VestingSchedule storage schedule = vestingSchedules[msg.sender];
        require(schedule.totalAmount > 0, "No vesting schedule");
        require(!schedule.revoked, "Vesting revoked");

        uint256 vested = vestedAmount(msg.sender);
        uint256 releasable = vested - schedule.released;
        require(releasable > 0, "Nothing to release");

        schedule.released += releasable;
        totalVested -= releasable;
        balanceOf[msg.sender] += releasable;
        emit TokensReleased(msg.sender, releasable);
        emit Transfer(address(this), msg.sender, releasable);
    }

    /**
     * @dev Revoke vesting schedule (only owner)
     */
    function revokeVesting(address beneficiary) external onlyOwner {
        VestingSchedule storage schedule = vestingSchedules[beneficiary];
        require(schedule.totalAmount > 0, "No vesting schedule");
        require(!schedule.revoked, "Already revoked");

        uint256 vested = vestedAmount(beneficiary);
        uint256 unvested = schedule.totalAmount - vested;

        schedule.revoked = true;

        // Release vested portion to beneficiary
        uint256 releasable = vested - schedule.released;
        if (releasable > 0) {
            schedule.released += releasable;
            balanceOf[beneficiary] += releasable;
            totalVested -= releasable;
            emit TokensReleased(beneficiary, releasable);
        }

        // Return unvested to owner
        if (unvested > 0) {
            balanceOf[owner] += unvested;
            totalVested -= unvested;
        }

        emit VestingRevoked(beneficiary, unvested);
    }

    /**
     * @dev Get vesting info for a beneficiary
     */
    function getVestingInfo(address beneficiary) external view returns (
        uint256 total,
        uint256 vested,
        uint256 released,
        uint256 releasable,
        bool revoked
    ) {
        VestingSchedule memory schedule = vestingSchedules[beneficiary];
        uint256 _vested = vestedAmount(beneficiary);
        return (
            schedule.totalAmount,
            _vested,
            schedule.released,
            _vested - schedule.released,
            schedule.revoked
        );
    }

    /**
     * @dev Get number of vesting beneficiaries
     */
    function getVestingBeneficiaryCount() external view returns (uint256) {
        return vestingBeneficiaries.length;
    }
}
